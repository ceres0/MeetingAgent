"""Score B0/R1/R2 using frozen real cross-encoder outputs, original parent packing."""

import argparse
import csv
import json
import time
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, oracle, reachable, score, sha, spans

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.local_reranker import digest, rank_by_scores
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import Chunk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, default=Path("reports/reranker-v1"))
    parser.add_argument(
        "--baseline", type=Path, default=Path("reports/dependency-repair-v1/b0-replay")
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw_scores = list(
        map(json.loads, (args.experiment / "inference/scores.jsonl").read_text().splitlines())
    )
    status = json.loads((args.experiment / "inference/summary.json").read_text())
    assert status["status"] == "completed"
    jobs = json.loads((args.experiment / "jobs.json").read_text())["jobs"]
    assert len(jobs) == len(raw_scores) == 48
    assert len({r["question_id"] for r in raw_scores}) == len(raw_scores)
    scored = {r["question_id"]: r for r in raw_scores}
    by_job = {j["question_id"]: j for j in jobs}
    identity = json.loads((args.experiment / "inference/identity.json").read_text())
    assert identity["jobs_sha256"] == sha(args.experiment / "jobs.json")
    args.output.mkdir(parents=True, exist_ok=False)
    dump(
        args.output / "manifest.json",
        {
            "scoring_identity": identity,
            "jobs_sha256": sha(args.experiment / "jobs.json"),
            "scores_sha256": sha(args.experiment / "inference/scores.jsonl"),
            "baseline_sha256": sha(args.baseline / "cases.jsonl"),
            "script_sha256": sha(__file__),
            "arms": ["B0", "R1_fused20", "R2_route_union"],
            "packer": "unchanged parent-context-v1",
            "max_chars": 6000,
            "top_k": 6,
            "candidate_limit": 20,
            "score_direction": "higher raw logit first; ties keep initial RRF order",
        },
    )
    root = Path(__file__).resolve().parents[1]
    (args.output / "source").mkdir()
    for path in [
        Path(__file__),
        root / "src/meeting_agent/local_reranker.py",
        root / "src/meeting_agent/parent_context.py",
    ]:
        (args.output / "source" / path.name).write_bytes(path.read_bytes())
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
    with (
        (args.output / "per_question.jsonl").open("x") as out,
        (args.output / "evidence_trace.jsonl").open("x") as tf,
    ):
        for line in (args.baseline / "cases.jsonl").read_text().splitlines():
            case = json.loads(line)
            qid = case["question_id"]
            job = by_job[qid]
            h = hierarchies[case["meeting_id"]]
            raw = scored[qid]
            by_id = {c.chunk_id: c for c in h.children}
            assert raw["query_sha256"] == digest(case["question"])
            assert {p["chunk_id"] for p in raw["pairs"]} == {
                p["chunk_id"] for p in job["route_union"]
            }
            for pair in raw["pairs"]:
                assert digest(by_id[pair["chunk_id"]].text) == pair["text_sha256"]
            scores = {p["chunk_id"]: p["score"] for p in raw["pairs"]}
            pools = {
                "B0": case["candidates"],
                "R1_fused20": rank_by_scores(
                    case["candidates"],
                    {r["chunk_id"]: scores[r["chunk_id"]] for r in case["candidates"]},
                ),
                "R2_route_union": rank_by_scores(job["route_union"], scores),
            }
            assert {r["chunk_id"] for r in pools["B0"]} == {
                r["chunk_id"] for r in pools["R1_fused20"]
            }
            arms = {}
            for arm, pool in pools.items():
                started = time.perf_counter()
                context, packing = pack_parent_context(
                    h, pool, case["question"], max_chars=6000, top_k=6
                )
                packing_ms = (time.perf_counter() - started) * 1000
                metrics = score(case["gold_spans"], context)
                if arm == "B0":
                    assert metrics == case["B0"]
                parent_score = score(case["gold_spans"], reachable(h, pool))
                o3 = oracle(h, case["gold_spans"], pool, case["question"])
                arms[arm] = {
                    "metrics": metrics,
                    "candidate_ranks": pool,
                    "parent_union_coverage": parent_score,
                    "O3": o3,
                    "packing": packing,
                    "packing_ms": packing_ms,
                }
                candidate_children = [by_id[r["chunk_id"]] for r in pool]
                arms[arm]["candidate_child_coverage"] = score(
                    case["gold_spans"], candidate_children
                )
                for i, (g, coverage) in enumerate(
                    zip(case["gold_spans"], metrics["spans"], strict=True)
                ):
                    parent_covered = parent_score["spans"][i]["complete"]
                    reason = (
                        "returned"
                        if coverage["complete"]
                        else "candidate_parent_union_missing"
                        if not parent_covered
                        else "return_selection_or_crop_loss"
                    )
                    tf.write(
                        json.dumps(
                            {
                                "question_id": qid,
                                "evidence_id": f"{qid}:e{i + 1}",
                                "arm": arm,
                                "gold_source_span": g,
                                "coverage": coverage,
                                "parent_union_complete": parent_covered,
                                "observed_stage": reason,
                                "returned_source_spans": spans(context),
                                "semantic_sufficiency": "not_human_verified",
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            row = {
                "question_id": qid,
                "meeting_id": case["meeting_id"],
                "group": case["group"],
                "answerable": bool(case["gold_spans"]),
                "arms": arms,
                "union_scoring_ms": raw["elapsed_ms"],
                "fused20_pair_count": len(case["candidates"]),
                "union_pair_count": len(raw["pairs"]),
            }
            records.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    summaries = {}
    for group in ("regression", "used_validation"):
        positive = [r for r in records if r["group"] == group and r["answerable"]]
        summaries[group] = {}
        for arm in ("B0", "R1_fused20", "R2_route_union"):
            summaries[group][arm] = {
                "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in positive),
                "answerable": len(positive),
                "macro_span_recall": mean(
                    r["arms"][arm]["metrics"]["span_recall"] for r in positive
                ),
                "mean_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in positive),
                "candidate_child_complete": sum(
                    r["arms"][arm]["candidate_child_coverage"]["complete"] for r in positive
                ),
                "candidate_parent_union_complete": sum(
                    r["arms"][arm]["parent_union_coverage"]["complete"] for r in positive
                ),
                "O3_feasible": sum(r["arms"][arm]["O3"]["status"] == "feasible" for r in positive),
                "O3_unknown": sum(r["arms"][arm]["O3"]["status"] == "unknown" for r in positive),
                "wins": [
                    r["question_id"]
                    for r in positive
                    if not r["arms"]["B0"]["metrics"]["complete"]
                    and r["arms"][arm]["metrics"]["complete"]
                ],
                "losses": [
                    r["question_id"]
                    for r in positive
                    if r["arms"]["B0"]["metrics"]["complete"]
                    and not r["arms"][arm]["metrics"]["complete"]
                ],
                "remaining": [
                    {
                        "question_id": r["question_id"],
                        "missing_evidence_ids": [
                            f"{r['question_id']}:e{i + 1}"
                            for i, g in enumerate(r["arms"][arm]["metrics"]["spans"])
                            if not g["complete"]
                        ],
                    }
                    for r in positive
                    if not r["arms"][arm]["metrics"]["complete"]
                ],
            }
    tokens = [p["pair_tokens"] for r in raw_scores for p in r["pairs"]]
    dump(
        args.output / "summary.json",
        {
            "status": "completed",
            "groups": summaries,
            "model_identity": identity["identity"],
            "total_pairs": len(tokens),
            "max_pair_tokens": max(tokens),
            "mean_pair_tokens": mean(tokens),
            "truncated_pairs": 0,
            "inference": status,
            "mean_union_scoring_ms": mean(r["union_scoring_ms"] for r in records),
            "fresh_holdout": False,
            "answer_model_evaluated": False,
        },
    )
    with (args.output / "per_question_comparison.csv").open("x", newline="") as f:
        writer = csv.writer(f)
        names = ("B0", "R1_fused20", "R2_route_union")
        writer.writerow(
            ["question_id", "group", "answerable"]
            + [f"{a}_{m}" for m in ("complete", "span_recall", "chars") for a in names]
        )
        for r in records:
            writer.writerow(
                [r["question_id"], r["group"], r["answerable"]]
                + [
                    r["arms"][a]["metrics"][m]
                    for m in ("complete", "span_recall", "chars")
                    for a in names
                ]
            )
    print(
        json.dumps(
            {
                g: {a: {k: v for k, v in s.items() if k != "remaining"} for a, s in rows.items()}
                for g, rows in summaries.items()
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
