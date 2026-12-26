"""Freeze and evaluate candidate-supported source-link return priorities.

All existing cases are used data. Raw R1 candidates and scores remain fixed;
only the order in which original parents receive the original budget changes.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from evaluate_cross_parent_context import load_inputs
from trace_cross_parent_context import missing
from trace_dependency_experiment import dump, score, sha

from meeting_agent.linked_parent_selection import pack_linked_parent_context
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.retrieval_metrics import complete, ranked_metrics

STUDY = Path("reports/anchor-budget-v1")


def evaluate(output):
    output.mkdir(parents=True, exist_ok=False)
    cases, hs = load_inputs()
    previous = json.loads(Path("reports/cross-parent-context-v1/experiment/preregistration.json").read_text())
    for path, expected in previous["input_sha256"].items():
        assert sha(Path(path)) == expected, path
    paths = [Path("src/meeting_agent") / n for n in (
        "linked_parent_selection.py", "cross_parent_context.py", "chunk_context.py",
        "parent_context.py", "evidence_packing.py", "chunking.py", "schemas.py", "retrieval_metrics.py",
        "retrieval.py", "hybrid_evaluation.py",
    )] + [Path(__file__), Path("scripts/evaluate_cross_parent_context.py"),
          Path("scripts/trace_cross_parent_context.py"), Path("scripts/trace_dependency_experiment.py")]
    dump(output / "manifest.json", {
        "frozen_at": datetime.now(UTC).isoformat(),
        "arms": {"R1": "original raw-child model scores and original parent packer",
                 "linked": "candidate-supported direct source links pair original parents for budget priority"},
        "fixed": {"candidate_count": 20, "return_units": 6, "max_chars": 6000,
                  "parent_max_chars": 1500, "source_link_context_chars": 400,
                  "gold_unchanged": True, "initial_ranks_unchanged": True,
                  "model_calls": 0, "network_calls": 0, "original_legal_return_family": True},
        "all_data_used": True, "new_holdout": False, "no_tuning_after_outcomes": True,
        "input_sha256": previous["input_sha256"],
        "source_sha256": {str(p): sha(p) for p in paths},
        "protocol_sha256": {str(STUDY / "preregistration.md"): sha(STUDY / "preregistration.md")},
        "worktree_status": subprocess.check_output(["git", "status", "--short"], text=True),
    })
    (output / "source").mkdir()
    for path in paths:
        (output / "source" / path.name).write_bytes(path.read_bytes())
    (output / "preregistration.md").write_bytes((STUDY / "preregistration.md").read_bytes())
    records, traces = [], []
    for case in cases:
        h = hs[case["meeting_id"]]
        by = {c.chunk_id: c for c in h.children}
        parents = {p.chunk_id: p for p in h.parents}
        candidates = case["R1"]["candidate_ranks"]
        before = json.dumps({"children": [c.model_dump(mode="json") for c in h.children],
                             "parents": [p.model_dump(mode="json") for p in h.parents],
                             "candidates": candidates}, sort_keys=True)
        arms = {}
        gold = [(g["char_start"], g["char_end"]) for g in case["gold_spans"]]
        candidate_metrics = ranked_metrics(gold, [
            [(parents[by[r["chunk_id"]].parent_id].char_start,
              parents[by[r["chunk_id"]].parent_id].char_end)] for r in candidates
        ])
        for name, packer in (("R1", pack_parent_context), ("linked", pack_linked_parent_context)):
            start = time.perf_counter()
            returned, packing = packer(h, candidates, case["question"], top_k=6, max_chars=6000)
            elapsed_ms = (time.perf_counter() - start) * 1000
            metrics = score(case["gold_spans"], returned)
            assert len(returned) <= 6 and metrics["chars"] <= 6000
            assert all(c.text == h.transcript[c.char_start:c.char_end] and len(c.text) <= 1500 for c in returned)
            intervals = sorted((c.char_start, c.char_end) for c in returned)
            assert all(a[1] <= b[0] for a, b in zip(intervals, intervals[1:], strict=False))
            if name == "R1":
                assert metrics == case["R1"]["metrics"], case["question_id"]
            arms[name] = {"metrics": metrics, "packing": packing, "packing_ms": elapsed_ms}
            reachable = [(parents[by[r["chunk_id"]].parent_id].char_start,
                          parents[by[r["chunk_id"]].parent_id].char_end) for r in candidates]
            for index, evidence in enumerate(case["gold_spans"]):
                span = (evidence["char_start"], evidence["char_end"])
                done, pool = complete(span, intervals), complete(span, reachable)
                traces.append({
                    "question_id": case["question_id"], "meeting_id": case["meeting_id"],
                    "group": case["group"], "arm": name, "evidence_index": index, "gold": evidence,
                    "final_complete": done, "candidate_parent_pool_complete": pool,
                    "observed_stage": "returned" if done else "return_priority_or_crop" if pool else "candidate_pool_source_gap",
                    "missing": [{"char_start": a, "char_end": b, "text": h.transcript[a:b]} for a, b in missing(span, intervals)],
                    "returned_source_spans": metrics["source_spans"],
                    "parent_evidence_completion_rank": candidate_metrics["evidence_completion_ranks"][index],
                })
        after = json.dumps({"children": [c.model_dump(mode="json") for c in h.children],
                            "parents": [p.model_dump(mode="json") for p in h.parents],
                            "candidates": candidates}, sort_keys=True)
        assert before == after
        records.append({"question_id": case["question_id"], "meeting_id": case["meeting_id"],
                        "group": case["group"], "answerable": bool(gold), "arms": arms,
                        "original_candidate_ranks": candidates, "fixed_parent_pool_metrics": candidate_metrics})
    frozen = json.loads((output / "manifest.json").read_text())
    for filename, expected in (frozen["source_sha256"] | frozen["input_sha256"] | frozen["protocol_sha256"]).items():
        assert sha(Path(filename)) == expected, filename
    for name, rows in (("per_question.jsonl", records), ("evidence_trace.jsonl", traces)):
        with (output / name).open("x") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = {}
    for group in ("regression", "used_validation", "used_validation_v3"):
        rows = [r for r in records if r["group"] == group and r["answerable"]]
        summary[group] = {}
        for arm in ("R1", "linked"):
            summary[group][arm] = {
                "answerable": len(rows), "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in rows),
                "macro_span_recall": mean(r["arms"][arm]["metrics"]["span_recall"] for r in rows),
                "mean_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in rows),
                "mean_packing_ms": mean(r["arms"][arm]["packing_ms"] for r in rows),
                "wins": [r["question_id"] for r in rows if r["arms"][arm]["metrics"]["complete"] and not r["arms"]["R1"]["metrics"]["complete"]],
                "losses": [r["question_id"] for r in rows if not r["arms"][arm]["metrics"]["complete"] and r["arms"]["R1"]["metrics"]["complete"]],
            }
    dump(output / "summary.json", {"status": "completed", "groups": summary,
                                   "model_calls": 0, "network_calls": 0, "new_holdout": False})
    with (output / "per_question_comparison.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["question_id", "group", "answerable"] + [f"{a}_{m}" for a in ("R1", "linked") for m in ("complete", "span_recall", "chars")])
        for row in records:
            writer.writerow([row["question_id"], row["group"], row["answerable"]] + [row["arms"][a]["metrics"][m] for a in ("R1", "linked") for m in ("complete", "span_recall", "chars")])
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=STUDY / "replay")
    evaluate(parser.parse_args().output)
