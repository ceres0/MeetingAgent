"""Isolated return selection/allocation replay; fixed original candidate lists."""

import argparse
import csv
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, score, sha, spans

from meeting_agent.budget_selection import pack_budget_selection
from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import Chunk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, default=Path("reports/dependency-repair-v1/b0-replay")
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    arm_names = ("B0", "budget_whole", "budget_crop")
    files = [
        root / "src/meeting_agent" / n
        for n in ("budget_selection.py", "parent_context.py", "evidence_packing.py")
    ] + [Path(__file__)]
    dump(
        args.output / "manifest.json",
        {
            "started_at": datetime.now(UTC).isoformat(),
            "baseline_sha256": sha(args.baseline / "cases.jsonl"),
            "source_sha256": {str(f.relative_to(root)): sha(f) for f in files},
            "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            "git_status": subprocess.check_output(["git", "status", "--short"], text=True),
            "scope": "fixed B0 children, parents, candidates, initial scores/order, 6 units and 6000 source characters",
            "arms": list(arm_names),
            "selection_rule": "Whole-parent additive rank support; optional existing last-anchor crop. No query/gold-tuned weights.",
            "acceptance": "Report gains and losses separately. Do not promote without source-independent verification. No parameter tuning after replay.",
            "fresh_holdout": False,
            "model_calls": 0,
            "index_writes": 0,
            "argv": __import__("sys").argv,
        },
    )
    (args.output / "source").mkdir()
    for f in files:
        (args.output / "source" / f.name).write_bytes(f.read_bytes())
    hierarchies = {}
    for path in (args.baseline / "hierarchies").glob("*.json"):
        h = json.loads(path.read_text())
        hierarchies[h["meeting_id"]] = ChunkHierarchy(
            children=[Chunk.model_validate(c) for c in h["children"]],
            parents=[Chunk.model_validate(c) for c in h["parents"]],
            transcript=h["transcript"],
            config=RefinedSemanticChunkingConfig(**h["config"]),
            diagnostics=h["diagnostics"],
        )
    records = []
    with (args.output / "per_question.jsonl").open("x") as out:
        for line in (args.baseline / "cases.jsonl").read_text().splitlines():
            case = json.loads(line)
            h = hierarchies[case["meeting_id"]]
            initial = json.dumps(case["candidates"], sort_keys=True)
            arms = {}
            for arm in arm_names:
                started = time.perf_counter()
                if arm == "B0":
                    chunks, trace = pack_parent_context(h, case["candidates"], case["question"])
                else:
                    chunks, trace = pack_budget_selection(
                        h, case["candidates"], case["question"], policy=arm
                    )
                elapsed = (time.perf_counter() - started) * 1000
                assert json.dumps(case["candidates"], sort_keys=True) == initial
                assert sum(len(c.text) for c in chunks) <= 6000 and len(chunks) <= 6
                assert all(c.text == h.transcript[c.char_start : c.char_end] for c in chunks)
                metrics = score(case["gold_spans"], chunks)
                if arm == "B0":
                    assert metrics == case["B0"]
                else:
                    check, _ = pack_parent_context(
                        h, trace["selected_anchor_order"], case["question"]
                    )
                    assert spans(check) == spans(chunks)
                arms[arm] = {"metrics": metrics, "trace": trace, "elapsed_ms": elapsed}
            r = {
                "question_id": case["question_id"],
                "meeting_id": case["meeting_id"],
                "group": case["group"],
                "answerable": bool(case["gold_spans"]),
                "arms": arms,
            }
            records.append(r)
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            print(
                case["question_id"], [arms[a]["metrics"]["complete"] for a in arm_names], flush=True
            )
    summaries = {}
    for group in ("regression", "used_validation"):
        positive = [r for r in records if r["group"] == group and r["answerable"]]
        summaries[group] = {}
        for arm in arm_names:
            summaries[group][arm] = {
                "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in positive),
                "answerable": len(positive),
                "macro_span_recall": mean(
                    r["arms"][arm]["metrics"]["span_recall"] for r in positive
                ),
                "mean_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in positive),
                "mean_pack_ms": mean(r["arms"][arm]["elapsed_ms"] for r in positive),
                "wins": [
                    r["question_id"]
                    for r in positive
                    if r["arms"][arm]["metrics"]["complete"]
                    and not r["arms"]["B0"]["metrics"]["complete"]
                ],
                "losses": [
                    r["question_id"]
                    for r in positive
                    if not r["arms"][arm]["metrics"]["complete"]
                    and r["arms"]["B0"]["metrics"]["complete"]
                ],
                "remaining": [
                    {
                        "question_id": r["question_id"],
                        "missing_evidence_ids": [
                            f"{r['question_id']}:e{i + 1}"
                            for i, s in enumerate(r["arms"][arm]["metrics"]["spans"])
                            if not s["complete"]
                        ],
                    }
                    for r in positive
                    if not r["arms"][arm]["metrics"]["complete"]
                ],
            }
    dump(
        args.output / "summary.json",
        {"status": "completed", "groups": summaries, "completed_at": datetime.now(UTC).isoformat()},
    )
    with (args.output / "per_question_comparison.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["question_id", "group", "answerable"]
            + [
                f"{a}_{metric}"
                for metric in ("complete", "span_recall", "chars")
                for a in arm_names
            ]
        )
        for r in records:
            w.writerow(
                [r["question_id"], r["group"], r["answerable"]]
                + [
                    r["arms"][a]["metrics"][m]
                    for m in ("complete", "span_recall", "chars")
                    for a in arm_names
                ]
            )
    print(
        json.dumps(
            {
                g: {a: {k: v for k, v in s.items() if k != "remaining"} for a, s in rows.items()}
                for g, rows in summaries.items()
            }
        )
    )


if __name__ == "__main__":
    main()
