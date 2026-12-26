"""B0/B1/B2 return-layer replay with byte-identical cached candidate ranks."""

import argparse
import csv
import hashlib
import json
import time
from dataclasses import asdict
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, score, sha, spans

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.config import Settings
from meeting_agent.dependency_returns import expand_dependency_returns, protect_return_boundaries
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_dependencies import extract_dependencies
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import Chunk, TranscriptSegment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    paths = [
        root / "src/meeting_agent" / n
        for n in ("local_dependencies.py", "dependency_returns.py", "parent_context.py")
    ] + [Path(__file__)]
    manifest = {
        "phase": "fixed_candidate_return_replay",
        "baseline_summary_sha256": sha(args.baseline / "summary.json"),
        "baseline_cases_sha256": sha(args.baseline / "cases.jsonl"),
        "source_sha256": {str(p.relative_to(root)): sha(p) for p in paths},
        "arms": {
            "B0": "unchanged",
            "B1": "return boundary repair only; index children, macro topics and ranks unchanged",
            "B2": "one-hop antecedent expansion before trigger; B0 cuts and initial ranking unchanged",
        },
        "limits": {
            "soft_target": 1000,
            "hard_parent_cap": 1500,
            "source_chars": 6000,
            "return_units": 6,
        },
        "preregistration": "No block-length search or parameter selection on outcome; B1+B2 not evaluated.",
        "endpoint_calls": 0,
        "argv": __import__("sys").argv,
    }
    dump(args.output / "manifest.json", manifest)
    source_dir = args.output / "source"
    source_dir.mkdir()
    for p in paths:
        (source_dir / p.name).write_bytes(p.read_bytes())
    hierarchies = {}
    views = {}
    relation_records = []
    boundary_records = []
    for path in sorted((args.baseline / "hierarchies").glob("*.json")):
        h = json.loads(path.read_text())
        hi = ChunkHierarchy(
            children=[Chunk.model_validate(c) for c in h["children"]],
            parents=[Chunk.model_validate(c) for c in h["parents"]],
            transcript=h["transcript"],
            config=RefinedSemanticChunkingConfig(**h["config"]),
            diagnostics=h["diagnostics"],
        )
        mid = h["meeting_id"]
        hierarchies[mid] = hi
        started = time.perf_counter()
        view, diagnostic = protect_return_boundaries(hi, enabled=True)
        views[mid] = view
        assert hi.children == view.children
        assert hi.diagnostics["logical_region_spans"] == view.diagnostics["logical_region_spans"]
        assert "".join(c.text for c in view.parents) == hi.transcript
        boundary_records.append(
            {
                "meeting_id": mid,
                "diagnostics": diagnostic,
                "ms": (time.perf_counter() - started) * 1000,
                "B0": spans(hi.parents),
                "B1": spans(view.parents),
            }
        )
        units, relations, diag = extract_dependencies(
            mid,
            hi.transcript,
            [TranscriptSegment.model_validate(s) for p in h["parents"] for s in p["segments"]],
        )
        by_id = {u.unit_id: u for u in units}
        relation_records.append(
            {
                "meeting_id": mid,
                "relations": [
                    asdict(r)
                    | {
                        "antecedent": asdict(by_id[r.antecedent_id]),
                        "dependent": asdict(by_id[r.dependent_id]),
                    }
                    for r in relations
                ],
                "diagnostics": diag,
            }
        )
    dump(args.output / "boundary-changes.json", boundary_records)
    dump(
        args.output / "dependency-review.json",
        {"status": "pending_human_review", "sources": relation_records},
    )
    records = []
    services = {
        arm: RetrievalService(
            Settings(
                _env_file=None,
                chunking_engine="v31",
                budget_parent_passages=True,
                retrieval_structure="parent_child",
                retrieval_pipeline="standard",
                context_packing="parent",
                child_search_context=False,
                parent_dependency_overlap=False,
                dependency_protect_cut=arm == "B1",
                dependency_return_expansion=arm == "B2",
            )
        )
        for arm in ("B0", "B1", "B2")
    }
    baseline_trace = {
        row["evidence_id"]: row
        for row in (
            json.loads(line)
            for line in (args.baseline / "evidence_trace.jsonl").read_text().splitlines()
        )
    }
    with (
        (args.output / "per_question.jsonl").open("x") as out,
        (args.output / "evidence_trace.jsonl").open("x") as trace,
    ):
        for line in (args.baseline / "cases.jsonl").read_text().splitlines():
            case = json.loads(line)
            hi = hierarchies[case["meeting_id"]]
            candidates = case["candidates"]
            immutable = json.dumps(candidates, sort_keys=True)
            arms = {}
            for arm in ("B0", "B1", "B2"):
                started = time.perf_counter()
                if arm == "B2":
                    chunks, packing = expand_dependency_returns(
                        hi, candidates, case["question"], enabled=True
                    )
                else:
                    chunks, packing = pack_parent_context(
                        hi if arm == "B0" else views[case["meeting_id"]],
                        candidates,
                        case["question"],
                    )
                latency = (time.perf_counter() - started) * 1000
                assert json.dumps(candidates, sort_keys=True) == immutable
                assert sum(len(c.text) for c in chunks) <= 6000 and len(chunks) <= 6
                assert all(c.text == hi.transcript[c.char_start : c.char_end] for c in chunks)
                assert sum(len(c.text) for c in chunks) == len("".join(c.text for c in chunks))
                assert all(
                    a.char_end <= b.char_start
                    for a, b in zip(
                        sorted(chunks, key=lambda c: c.char_start),
                        sorted(chunks, key=lambda c: c.char_start)[1:],
                        strict=False,
                    )
                )
                metrics = score(case["gold_spans"], chunks)
                runtime_started = time.perf_counter()
                runtime_chunks, _ = services[arm]._pack(
                    hi, candidates, case["question"], top_k=6, max_chars=6000
                )
                runtime_ms = (time.perf_counter() - runtime_started) * 1000
                assert spans(runtime_chunks) == spans(chunks), (
                    case["question_id"],
                    arm,
                    "runtime dispatch differs",
                )
                if arm == "B0":
                    assert metrics == case["B0"], case["question_id"]
                arms[arm] = {
                    "metrics": metrics,
                    "packing": packing,
                    "latency_ms": latency,
                    "runtime_pack_ms": runtime_ms,
                    "runtime_pack_source_parity": True,
                    "model_calls": 0,
                    "candidate_sha256": hashlib.sha256(immutable.encode()).hexdigest(),
                }
                for i, (gold, coverage) in enumerate(
                    zip(case["gold_spans"], metrics["spans"], strict=True)
                ):
                    trace.write(
                        json.dumps(
                            {
                                "question_id": case["question_id"],
                                "evidence_id": f"{case['question_id']}:e{i + 1}",
                                "meeting_id": case["meeting_id"],
                                "arm": arm,
                                "source_span": gold,
                                "coverage": coverage,
                                "actual_returned_source_spans": metrics["source_spans"],
                                "initial_ranking_unchanged": True,
                                "baseline_observed_loss_stage": baseline_trace[
                                    f"{case['question_id']}:e{i + 1}"
                                ]["observed_loss_stage"],
                                "observed_loss_stage": "returned"
                                if coverage["complete"]
                                else (
                                    baseline_trace[f"{case['question_id']}:e{i + 1}"][
                                        "observed_loss_stage"
                                    ]
                                    if metrics["source_spans"] == case["B0"]["source_spans"]
                                    else "experimental_return_change_requires_case_review"
                                ),
                                "semantic_sufficiency": "unverified",
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            record = {
                "question_id": case["question_id"],
                "meeting_id": case["meeting_id"],
                "group": case["group"],
                "answerable": bool(case["gold_spans"]),
                "arms": arms,
            }
            records.append(record)
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    summary = {}
    for group in ("regression", "used_validation"):
        positive = [r for r in records if r["group"] == group and r["answerable"]]
        summary[group] = {}
        for arm in ("B0", "B1", "B2"):
            wins = [
                r["question_id"]
                for r in positive
                if not r["arms"]["B0"]["metrics"]["complete"]
                and r["arms"][arm]["metrics"]["complete"]
            ]
            losses = [
                r["question_id"]
                for r in positive
                if r["arms"]["B0"]["metrics"]["complete"]
                and not r["arms"][arm]["metrics"]["complete"]
            ]
            summary[group][arm] = {
                "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in positive),
                "answerable": len(positive),
                "macro_span_recall": mean(
                    r["arms"][arm]["metrics"]["span_recall"] for r in positive
                ),
                "mean_source_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in positive),
                "mean_pack_ms": mean(r["arms"][arm]["latency_ms"] for r in positive),
                "wins": wins,
                "losses": losses,
                "incomplete": [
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
        {
            "status": "completed",
            "groups": summary,
            "b1_changed_boundary_count": sum(
                len(r["diagnostics"]["changed_boundaries"]) for r in boundary_records
            ),
            "b2_scheduled_expansions": sum(
                len(r["arms"]["B2"]["packing"]["B2"]["expansions"]) for r in records
            ),
            "b2_expansion_returned_chars": sum(
                r["arms"]["B2"]["packing"]["B2"]["expansion_returned_chars"] for r in records
            ),
            "network_calls": 0,
            "fresh_holdout": False,
        },
    )
    with (args.output / "per_question_comparison.csv").open("x", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "question_id",
                "group",
                "answerable",
                "B0_complete",
                "B1_complete",
                "B2_complete",
                "B0_span_recall",
                "B1_span_recall",
                "B2_span_recall",
                "B0_chars",
                "B1_chars",
                "B2_chars",
            ]
        )
        for r in records:
            writer.writerow(
                [r["question_id"], r["group"], r["answerable"]]
                + [
                    r["arms"][a]["metrics"][m]
                    for m in ("complete", "span_recall", "chars")
                    for a in ("B0", "B1", "B2")
                ]
            )
    print(
        json.dumps(
            {
                g: {
                    a: {k: v for k, v in row.items() if k != "incomplete"}
                    for a, row in arms.items()
                }
                for g, arms in summary.items()
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
