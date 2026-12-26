"""Shared, source-frozen evaluation helpers for the ordered retrieval study."""

import json
import os
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, oracle, reachable, score, sha

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.retrieval_metrics import ranked_metrics
from meeting_agent.schemas import Chunk

BASE = Path("reports/dependency-repair-v1/b0-replay")
STUDY = Path(os.environ.get("MEETING_RETRIEVAL_STUDY_DIR", "reports/retrieval-progression-v1"))


def load_sources():
    cases = list(map(json.loads, (BASE / "cases.jsonl").read_text().splitlines()))
    hs = {}
    for path in (BASE / "hierarchies").glob("*.json"):
        h = json.loads(path.read_text())
        hs[h["meeting_id"]] = ChunkHierarchy(
            children=[Chunk.model_validate(c) for c in h["children"]],
            parents=[Chunk.model_validate(c) for c in h["parents"]],
            transcript=h["transcript"],
            config=RefinedSemanticChunkingConfig(**h["config"]),
            diagnostics=h["diagnostics"],
        )
    return cases, hs


def evaluate(cases, hs, pools, output, *, baseline_arm, metadata):
    output.mkdir(parents=True, exist_ok=False)
    dump(
        output / "manifest.json",
        metadata
        | {
            "baseline_cases_sha256": sha(BASE / "cases.jsonl"),
            "limits": {
                "source_chars": 6000,
                "return_units": 6,
                "parent_target": 1000,
                "parent_cap": 1500,
            },
            "fresh_holdout": False,
            "gold_policy": "unchanged source-span references, not human verified",
        },
    )
    records = []
    with (output / "per_question.jsonl").open("x") as f:
        for c in cases:
            h = hs[c["meeting_id"]]
            by = {x.chunk_id: x for x in h.children}
            arms = {}
            for name, ranked in pools[c["question_id"]].items():
                evidence, trace = pack_parent_context(h, ranked, c["question"])
                final = score(c["gold_spans"], evidence)
                if name == "B0":
                    assert final == c["B0"]
                gold = [(g["char_start"], g["char_end"]) for g in c["gold_spans"]]
                items = [
                    [(by[r["chunk_id"]].char_start, by[r["chunk_id"]].char_end)] for r in ranked
                ]
                parents = [
                    [
                        (p.char_start, p.char_end)
                        for p in h.parents
                        if p.char_start < by[r["chunk_id"]].char_end
                        and by[r["chunk_id"]].char_start < p.char_end
                    ]
                    for r in ranked
                ]
                arms[name] = {
                    "candidate_ranks": ranked,
                    "final": final,
                    "packing": trace,
                    "child_metrics": ranked_metrics(gold, items),
                    "parent_metrics": ranked_metrics(gold, parents),
                    "pool_parent_coverage": score(c["gold_spans"], reachable(h, ranked)),
                    "O3": oracle(h, c["gold_spans"], ranked, c["question"]),
                }
            row = {
                "question_id": c["question_id"],
                "meeting_id": c["meeting_id"],
                "group": c["group"],
                "answerable": bool(c["gold_spans"]),
                "arms": arms,
            }
            records.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    summaries = {}
    for group in ("regression", "used_validation"):
        rows = [r for r in records if r["group"] == group and r["answerable"]]
        summaries[group] = {}
        for arm in records[0]["arms"]:
            values = [r["arms"][arm] for r in rows]
            summaries[group][arm] = {
                "answerable": len(rows),
                "complete": sum(v["final"]["complete"] for v in values),
                "macro_span_recall": mean(v["final"]["span_recall"] for v in values),
                "pool_parent_complete": sum(v["pool_parent_coverage"]["complete"] for v in values),
                "pool_parent_recall": mean(
                    v["pool_parent_coverage"]["span_recall"] for v in values
                ),
                "O3_feasible": sum(v["O3"]["status"] == "feasible" for v in values),
                "parent_recall_at_5": mean(
                    v["parent_metrics"]["at_k"]["5"]["recall"] for v in values
                ),
                "parent_mrr": mean(v["parent_metrics"]["rr_full_item_at_20"] for v in values),
                "mean_chars": mean(v["final"]["chars"] for v in values),
                "wins": [
                    r["question_id"]
                    for r in rows
                    if r["arms"][arm]["final"]["complete"]
                    and not r["arms"][baseline_arm]["final"]["complete"]
                ],
                "losses": [
                    r["question_id"]
                    for r in rows
                    if not r["arms"][arm]["final"]["complete"]
                    and r["arms"][baseline_arm]["final"]["complete"]
                ],
                "remaining": [
                    {
                        "question_id": r["question_id"],
                        "missing_evidence_ids": [
                            f"{r['question_id']}:e{i + 1}"
                            for i, s in enumerate(r["arms"][arm]["final"]["spans"])
                            if not s["complete"]
                        ],
                    }
                    for r in rows
                    if not r["arms"][arm]["final"]["complete"]
                ],
            }
    dump(
        output / "summary.json",
        {"status": "completed", "baseline_arm": baseline_arm, "groups": summaries},
    )
    print(
        json.dumps(
            {
                g: {a: {k: v for k, v in s.items() if k != "remaining"} for a, s in arms.items()}
                for g, arms in summaries.items()
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return records, summaries
