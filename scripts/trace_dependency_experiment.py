"""Frozen-route dependency experiment; source gold is used only in this offline tool."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import platform
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from diagnose_chunking_context import CachedEmbedder

from meeting_agent.chunking import _structure
from meeting_agent.chunking_evaluation import _children_hash
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import _interval_coverage, _load_dataset
from meeting_agent.hybrid_retrieval import RetrievalService, lexical_ranking, rrf
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.retrieval import chunk_transcript

ROOT = Path(__file__).resolve().parents[1]
ARM = "budget_passage_finechildren"
SOURCES = [
    ("regression", "hybrid-qa-v1.json", "regression.json"),
    ("used_validation", "chunking-core-holdout-v2.json", "holdout.json"),
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, obj):
    with Path(path).open("x", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def spans(chunks):
    return [{"char_start": c.char_start, "char_end": c.char_end} for c in chunks]


def intersect(a, b):
    return a["char_start"] < b["char_end"] and b["char_start"] < a["char_end"]


def score(gold, chunks):
    rows = [_interval_coverage(g["char_start"], g["char_end"], chunks) for g in gold]
    return {
        "complete": all(r["complete"] for r in rows) if rows else None,
        "span_recall": mean(r["complete"] for r in rows) if rows else None,
        "spans": rows,
        "chars": sum(len(c.text) for c in chunks),
        "source_spans": spans(chunks),
    }


def reachable(hierarchy, rows):
    by_id = {c.chunk_id: c for c in hierarchy.children}
    hits = [by_id[r["chunk_id"]] for r in rows]
    return [
        p
        for p in hierarchy.parents
        if any(p.char_start < c.char_end and c.char_start < p.char_end for c in hits)
    ]


def oracle(hierarchy, gold, candidates, question):
    """Construct actual-packer witnesses; conservative proofs, never greedy infeasibility."""
    if not gold:
        return {"status": "unknown", "reason": "unanswerable_no_required_spans"}
    available = reachable(hierarchy, candidates)
    if not all(
        _interval_coverage(g["char_start"], g["char_end"], available)["complete"] for g in gold
    ):
        return {
            "status": "infeasible_proven",
            "scope": "fixed B0 parent partition and these candidate anchors, including legal final crop",
            "reason": "required_source_outside_available_parent_union",
        }
    needed = [p for p in available if any(intersect(g, p.model_dump()) for g in gold)]
    if len(needed) > 6:
        return {
            "status": "infeasible_proven",
            "scope": "nonoverlapping B0 parents, at most six returned units",
            "reason": "more_than_six_distinct_required_parents",
            "required_parent_count": len(needed),
        }
    by_id = {c.chunk_id: c for c in hierarchy.children}
    anchors = {
        p.chunk_id: [
            r
            for r in candidates
            if p.char_start < by_id[r["chunk_id"]].char_end
            and by_id[r["chunk_id"]].char_start < p.char_end
        ]
        for p in needed
    }
    # All necessary full parents, or any one as the deterministic final crop.
    # Nonessential parents can change remaining budget/crop positions; failure
    # here therefore stays unknown, except for the union/count proofs above.
    attempts = 0
    for last in needed:
        prefix = [anchors[p.chunk_id][0] for p in needed if p.chunk_id != last.chunk_id]
        for anchor in anchors[last.chunk_id]:
            order = prefix + [anchor]
            returned, _ = pack_parent_context(hierarchy, order, question, top_k=6, max_chars=6000)
            attempts += 1
            if score(gold, returned)["complete"]:
                return {
                    "status": "feasible",
                    "scope": "actual parent packer, rank bypass only",
                    "candidate_order": order,
                    "source_spans": spans(returned),
                    "rendered_source_chars": len("".join(c.text for c in returned)),
                    "attempts": attempts,
                }
    return {
        "status": "unknown",
        "reason": "no witness in full-necessary-parents plus one final-crop enumeration; nonessential padding orders not enumerated",
        "minimum_full_required_parent_chars": sum(len(p.text) for p in needed),
        "attempts": attempts,
    }


def trace(case, hierarchy, saved, returned, packing, routes, fused_all):
    gold = case["expected"]["gold_spans"]
    candidates = saved["diagnostics"]["candidate_ranks"]
    parents = reachable(hierarchy, candidates)
    route_ids = set(routes[0]["bm25_ids"] + routes[0]["dense_ids"])
    route_parents = reachable(hierarchy, [{"chunk_id": c} for c in sorted(route_ids)])
    turns, _ = _structure(hierarchy.transcript, [])
    macro = hierarchy.diagnostics["logical_region_spans"]
    rows = []
    for i, g in enumerate(gold):
        related = [c for c in hierarchy.children if intersect(g, c.model_dump())]
        ids = {c.chunk_id for c in related}
        final = _interval_coverage(g["char_start"], g["char_end"], returned)
        parent_complete = _interval_coverage(g["char_start"], g["char_end"], parents)["complete"]
        route_complete = _interval_coverage(g["char_start"], g["char_end"], route_parents)[
            "complete"
        ]
        cropped = [
            s
            for s in packing["selected"]
            if s["cropped"]
            and intersect(
                g, {"char_start": s["parent_char_start"], "char_end": s["parent_char_end"]}
            )
        ]
        if final["complete"]:
            reason = "returned"
        elif not route_complete:
            reason = "not_in_recorded_top20_route_parent_union"
        elif not parent_complete:
            reason = "fusion_candidate_truncation"
        elif cropped:
            reason = "final_crop_removed_evidence"
        else:
            reason = "budget_or_six_return_slots_excluded_parent"
        rows.append(
            {
                "question_id": case["case_id"],
                "evidence_id": f"{case['case_id']}:e{i + 1}",
                "meeting_id": case["meeting_id"],
                "source_sha256": hashlib.sha256(hierarchy.transcript.encode()).hexdigest(),
                "source_spans": [{k: g[k] for k in ("char_start", "char_end")}],
                "quote": g["quote"],
                "required_information": case["expected"].get("required_facts", []),
                "information_mapping": "case-level only; gold has no verified individual fact-to-span mapping",
                "turns": [
                    {
                        "turn_id": f"{case['meeting_id']}:{t.start}:{t.end}",
                        "speaker": t.speaker,
                        "source_start": t.start,
                        "source_end": t.end,
                    }
                    for t in turns
                    if t.start < g["char_end"] and g["char_start"] < t.end
                ],
                "children": [c.model_dump(mode="json") for c in related],
                "macro_regions": [p for p in macro if intersect(g, p)],
                "return_parents": [
                    p.model_dump(mode="json")
                    for p in hierarchy.parents
                    if intersect(g, p.model_dump())
                ],
                "initial_routes": {
                    route: [
                        {"chunk_id": c, "rank": r + 1}
                        for r, c in enumerate(routes[0][route])
                        if c in ids
                    ]
                    for route in ("bm25_ids", "dense_ids")
                },
                "before_fusion_truncation": [r for r in fused_all if r["chunk_id"] in ids],
                "after_fusion_truncation": [r for r in candidates if r["chunk_id"] in ids],
                "reranking": {"enabled": False, "before_equals_after": True},
                "initial_recall_observability": "top20 per route recorded; deeper dense ranking not observed",
                "final_coverage": final,
                "actual_returned_source_spans": spans(returned),
                "observed_loss_stage": reason,
                "causal_hypothesis": None,
                "semantic_sufficiency": "not established by interval coverage",
                "gold_human_verified": False,
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    base = ROOT / "reports/chunking-budget-passages"
    profile = json.loads((base / "frozen-profile.json").read_text())
    imported_source_root = Path(inspect.getfile(RetrievalService)).resolve().parent
    source_match = {
        n: sha(imported_source_root / n) == h for n, h in profile["source_sha256"].items()
    }
    if not all(source_match.values()):
        raise ValueError("B0 frozen source drift: archive separately before continuing")
    manifest = {
        "status": "started",
        "started_at": datetime.now(UTC).isoformat(),
        "argv": __import__("sys").argv,
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "git_status": subprocess.check_output(["git", "status", "--short"], text=True),
        "code_sha256": {
            str(p.relative_to(ROOT)): sha(p)
            for p in sorted((ROOT / "src/meeting_agent").glob("*.py"))
        },
        "script_sha256": sha(__file__),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "seed": None,
        "randomness": "none; deterministic cached vectors and saved route ordering",
        "embedding": profile["embedding_identity"],
        "frozen_source_match": source_match,
        "imported_source_root": str(imported_source_root),
        "reproduction_note": "Use the archived pre-experiment package via PYTHONPATH after integration changes; workspace hashes and imported frozen source are distinct.",
        "baseline": "explicit selected v31 + budget passages; not repository v2 default",
        "limits": {
            "target": 1000,
            "parent_max": 1500,
            "source_chars": 6000,
            "returned_units": 6,
            "route_depth": 20,
            "fused_candidates": 20,
            "rrf_constant": 60,
            "reranker": None,
        },
        "coordinate_system": "Python Unicode code points in exact prepared transcript; zero-based half-open",
        "rendering": "sum len(raw source slices), equivalent to empty-separator concatenation; prompt metadata/JSON wrapper not budgeted by historical metric",
        "history_scope": "36 known questions (24 answerable) and 12 used-validation questions (8 answerable); no fresh holdout",
        "gold_policy": "unchanged, agent-authored/source-checked; no human dependency closure annotations",
        "files": {
            str(p.relative_to(ROOT)): sha(p)
            for p in [
                base / "regression.json",
                base / "holdout.json",
                base / "frozen-profile.json",
                ROOT / "reports/chunking-boundaries-v31/selection.json",
            ]
        },
    }
    dump(args.output / "manifest.json", manifest)
    cache = CachedEmbedder(
        ROOT / "runtime/chunking-evaluation/embedding-cache.db",
        profile["embedding_identity"]["fingerprint"],
        1024,
    )

    class Adapter:
        def fingerprint(self):
            return profile["embedding_identity"]["fingerprint"]

        def embed(self, texts):
            return cache.embed(texts)

    settings = Settings(
        _env_file=None,
        chunking_profile=ROOT / "reports/chunking-boundaries-v31/selection.json",
        chunking_backend="embedding",
        budget_parent_passages=True,
        child_search_context=False,
        parent_dependency_overlap=False,
        source_topic_refinement=False,
        max_context_chars=6000,
        retrieval_pipeline="standard",
        context_packing="parent",
        retrieval_fallback=False,
    )
    service = RetrievalService(settings, embedder=Adapter())
    dump(args.output / "resolved-config.json", asdict(service.chunking_config()))
    (args.output / "hierarchies").mkdir()
    summaries = []
    with (
        (args.output / "evidence_trace.jsonl").open("x") as tf,
        (args.output / "oracle_diagnostics.jsonl").open("x") as of,
        (args.output / "cases.jsonl").open("x") as cf,
    ):
        for group, data_name, report_name in SOURCES:
            data_path = ROOT / "data/local/meeting-corpus/evaluation" / data_name
            data, digest = _load_dataset(data_path)
            report = json.loads((base / report_name).read_text())
            assert digest == report["dataset"]["sha256"]
            case_records = {c["case_id"]: c for c in report["cases"]}
            meetings = {m["meeting_id"]: m for m in data["meetings"]}
            hierarchies = {}
            for mid, m in meetings.items():
                h = service.prepare_hierarchy(
                    "dependency-b0", mid, chunk_transcript(mid, m["transcript"])
                )
                frozen = next(
                    b for b in report["builds"] if b["source_meeting_id"] == mid and b["arm"] == ARM
                )
                assert _children_hash(h.children) == frozen["children_sha256"], mid
                assert spans(h.parents) == frozen["return_parent_spans"], mid
                hierarchies[mid] = h
                dump(
                    args.output / "hierarchies" / f"{mid}.json",
                    {
                        "meeting_id": mid,
                        "transcript": h.transcript,
                        "source_sha256": m["transcript_sha256"],
                        "config": asdict(h.config),
                        "diagnostics": h.diagnostics,
                        "children": [c.model_dump(mode="json") for c in h.children],
                        "parents": [p.model_dump(mode="json") for p in h.parents],
                    },
                )
                print("B0 exact build", mid, flush=True)
            group_rows = []
            for case in data["cases"]:
                h = hierarchies[case["meeting_id"]]
                saved = case_records[case["case_id"]]["arms"][ARM]
                routes = saved["diagnostics"]["query_routes"]
                assert (
                    len(routes) == 1
                    and routes[0]["query_sha256"]
                    == hashlib.sha256(case["question"].encode()).hexdigest()
                )
                bm25 = lexical_ranking(h.children, case["question"], 20)
                assert [r["chunk_id"] for r in bm25] == routes[0]["bm25_ids"]
                dense = [{"chunk_id": c} for c in routes[0]["dense_ids"]]
                fused_all = rrf([rrf([bm25]), rrf([dense])], limit=40)
                candidates = fused_all[:20]
                assert candidates == saved["diagnostics"]["candidate_ranks"]
                result, packing = pack_parent_context(
                    h, candidates, case["question"], top_k=6, max_chars=6000
                )
                assert spans(result) == [
                    {k: e[k] for k in ("char_start", "char_end")} for e in saved["evidence"]
                ]
                assert all(
                    hashlib.sha256(c.text.encode()).hexdigest() == e["text_sha256"]
                    for c, e in zip(result, saved["evidence"], strict=True)
                )
                gold = case["expected"]["gold_spans"]
                metrics = score(gold, result)
                assert metrics["complete"] == saved["context_all_evidence"]
                for row in trace(case, h, saved, result, packing, routes, fused_all):
                    tf.write(json.dumps(row, ensure_ascii=False) + "\n")
                all_anchors = [{"chunk_id": c.chunk_id} for c in h.children]
                o = {
                    "question_id": case["case_id"],
                    "meeting_id": case["meeting_id"],
                    "group": group,
                    "O1": {
                        "status": "unknown",
                        "reason": "necessary comprehension context and alternatives not human-verified",
                        "gold_literal_chars": sum(g["char_end"] - g["char_start"] for g in gold),
                        "scope": "raw literal span sum is only a diagnostic, not semantic feasibility",
                    },
                    "O2": oracle(h, gold, all_anchors, case["question"]),
                    "O3": oracle(h, gold, candidates, case["question"]),
                }
                of.write(json.dumps(o, ensure_ascii=False) + "\n")
                row = {
                    "group": group,
                    "question_id": case["case_id"],
                    "meeting_id": case["meeting_id"],
                    "question": case["question"],
                    "gold_spans": gold,
                    "required_facts": case["expected"].get("required_facts", []),
                    "candidates": candidates,
                    "routes": routes,
                    "B0": metrics,
                    "packing": packing,
                    "dataset_sha256": digest,
                }
                cf.write(json.dumps(row, ensure_ascii=False) + "\n")
                group_rows.append(row)
            positive = [r for r in group_rows if r["gold_spans"]]
            summaries.append(
                {
                    "group": group,
                    "questions": len(group_rows),
                    "answerable": len(positive),
                    "complete": sum(r["B0"]["complete"] for r in positive),
                    "macro_span_recall": mean(r["B0"]["span_recall"] for r in positive),
                    "dataset_sha256": digest,
                }
            )
    dump(
        args.output / "summary.json",
        {
            "status": "completed",
            "groups": summaries,
            "embedding_cache": cache.identity(),
            "reproduction": "all hierarchies, lexical top20, RRF scores/order, return spans/text hashes and scores match; dense top20 replayed from frozen real search, not searched again",
            "completed_at": datetime.now(UTC).isoformat(),
        },
    )
    cache.close()
    print(json.dumps(summaries))


if __name__ == "__main__":
    main()
