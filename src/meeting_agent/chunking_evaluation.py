"""Source-span ablations of child segmentation and parent context boundaries.

This runner never calls a planner, answer model, or answer judge. All chunking
parameters are frozen before loading cases. Gold evidence reaches scoring only.
The return-only comparisons assert identical child inventories and rankings.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import (
    CANDIDATE_LIMIT,
    TOP_K,
    EvaluationDatasetError,
    EvaluationProtocolError,
    _clean_diagnostics,
    _load_dataset,
    _score,
    _sha256,
    _stats,
    _summarize,
    _validate_result,
)
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.schemas import Chunk, MeetingInput, RetrievalFilters

PROTOCOL_VERSION = "source-span-chunking-ablation-v1"
COMPARISONS = {
    "parent_child_value": ("turn_flat", "turn_topic", "return granularity only"),
    "semantic_child_with_window": ("turn_window", "semantic_window", "child segmentation only"),
    "semantic_child_with_topic": ("turn_topic", "semantic_topic", "child segmentation only"),
    "topic_parent_with_turn": ("turn_window", "turn_topic", "parent boundary policy only"),
    "topic_parent_with_semantic": ("semantic_window", "semantic_topic", "parent boundary policy only"),
    "topic_overlap": ("semantic_topic", "semantic_topic_overlap", "overlap_turns: 0 to 1 only"),
}
DELTA_METRICS = (
    "context_all_evidence", "context_span_recall", "candidate_span_recall_at_20",
    "gold_character_precision", "context_chars", "context_redundancy", "observed_retrieval_ms",
)


def _arm_configs(semantic_backend: str, max_chars: int) -> dict[str, ChunkingConfig]:
    """The complete preregistered grid; never accepts questions or gold labels."""
    common = {
        "semantic_backend": semantic_backend, "max_child_chars": 900,
        "max_parent_chars": max_chars, "window_radius": 1,
        "similarity_threshold": 0.55, "min_semantic_chars": 80, "overlap_turns": 0,
    }
    return {
        name: ChunkingConfig(**(common | {"child_strategy": child, "parent_strategy": parent,
                                         "overlap_turns": overlap}))
        for name, child, parent, overlap in (
            ("turn_flat", "turn", "flat", 0),
            ("turn_topic", "turn", "topic", 0),
            ("turn_window", "turn", "window", 0),
            ("semantic_window", "semantic", "window", 0),
            ("semantic_topic", "semantic", "topic", 0),
            ("semantic_topic_overlap", "semantic", "topic", 1),
        )
    }


def _canonical_hash(value) -> str:
    return _sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _children_hash(children: list[Chunk]) -> str:
    # A parent ID describes return expansion and is intentionally outside the
    # retrieval representation; all remaining child metadata must be identical.
    records = []
    for child in children:
        record = child.model_dump(exclude={"parent_id"})
        # Optional index-only context was added after the frozen v2 benchmark.
        # An unused representation extension must preserve its historical hash.
        for field in ("search_text", "search_context_spans", "search_context_reason"):
            if not record.get(field):
                record.pop(field, None)
        records.append(record)
    return _canonical_hash(records)


def _merge(intervals) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _context_efficiency(case: dict, evidence: list[Chunk]) -> dict:
    source = _merge((chunk.char_start, chunk.char_end) for chunk in evidence)
    gold = _merge((span["char_start"], span["char_end"]) for span in case["expected"]["gold_spans"])
    unique_chars = sum(end - start for start, end in source)
    returned_chars = sum(len(chunk.text) for chunk in evidence)
    gold_chars = sum(max(0, min(end, high) - max(start, low))
                     for start, end in source for low, high in gold)
    return {
        "context_unique_chars": unique_chars, "context_gold_chars": gold_chars,
        "gold_character_precision": (gold_chars / unique_chars if unique_chars else 0.0)
        if case["expected"]["type"] == "answer" else None,
        "context_redundancy": (returned_chars - unique_chars) / returned_chars if returned_chars else 0.0,
    }


def _validate_hierarchy_result(hierarchy, evidence, diagnostics, mode, meeting_id, transcript,
                               max_chars, question) -> list[Chunk]:
    if (diagnostics.get("profile") != "controlled_parent_child"
            or diagnostics.get("packer_version") != "parent-context-v1"):
        raise EvaluationProtocolError("Ablation requires the controlled parent-child packer.")
    # Reuse the existing strict scope, candidate, source-offset and budget
    # validator. Only the deliberately changed packer profile differs.
    compatible = dict(diagnostics, profile="controlled_common_packer")
    return _validate_result(hierarchy.children, evidence, compatible, mode, meeting_id,
                            transcript, max_chars, question)


def _safe_diagnostics(diagnostics: dict) -> dict:
    clean = _clean_diagnostics(diagnostics)
    for key in ("eligible_child_count", "filter_scope"):
        if key in diagnostics:
            clean[key] = diagnostics[key]
    clean["selected"] = [{key: row[key] for key in (
        "chunk_id", "char_start", "char_end", "source_chunk_ids", "parent_ids", "cropped",
    ) if key in row} for row in diagnostics.get("selected", [])]
    return clean


def _chunking_diagnostics(diagnostics: dict) -> dict:
    allowed = (
        "version", "semantic_backend", "semantic_backend_description", "child_count", "parent_count",
        "explicit_topic_boundaries", "inferred_topic_boundaries", "parent_cap_splits", "child_cap_splits",
        "overlap_skipped_for_cap", "topic_parent_boundaries_independent_of_children",
    )
    return {key: diagnostics[key] for key in allowed if key in diagnostics}


def _summary(rows: list[dict], arm: str) -> dict:
    result = _summarize(rows, arm)
    successful = [row["arms"][arm] for row in rows if row["arms"][arm]["status"] == "ok"]
    for output, key in (
        ("mean_gold_character_precision", "gold_character_precision"),
        ("mean_context_unique_chars", "context_unique_chars"),
        ("mean_context_redundancy", "context_redundancy"),
        ("mean_retrieval_ms", "observed_retrieval_ms"),
        ("mean_child_count", "child_count"), ("mean_parent_count", "parent_count"),
    ):
        values = [row[key] for row in successful if row.get(key) is not None]
        result[output] = mean(values) if values else None
    # The runner reports observed retrieval latency, never claims every arm is
    # equally cold or labels an unchecked embedding cache as warm.
    result.pop("mean_warm_retrieval_ms", None)
    return result


def _delta_stats(values: list[float], groups: list[str] | None = None) -> dict:
    if not values:
        return {"count": 0, "mean_delta": None, "bootstrap_95_percent_ci": None,
                "independent_group_count": 0, "increased": 0, "equal": 0, "decreased": 0}
    grouped: dict[str, list[float]] = {}
    for group, value in zip(groups if groups is not None else map(str, range(len(values))), values, strict=True):
        grouped.setdefault(group, []).append(value)
    blocks = list(grouped.values())
    generator = random.Random(20260915)
    draws = sorted(mean(value for block in generator.choices(blocks, k=len(blocks)) for value in block)
                   for _ in range(1000))
    return {
        "count": len(values), "mean_delta": mean(values),
        "independent_group_count": len(blocks),
        "bootstrap_95_percent_ci": [draws[24], draws[974]],
        "increased": sum(value > 0 for value in values),
        "equal": sum(value == 0 for value in values),
        "decreased": sum(value < 0 for value in values),
    }


def _paired(rows: list[dict], before: str, after: str) -> dict:
    paired = [row for row in rows if all(row["arms"][arm]["status"] == "ok" for arm in (before, after))]
    deltas = [{"case_id": row["case_id"], "benchmark_split": row["benchmark_split"], "group_id": row["group_id"], **{
        metric: row["arms"][after][metric] - row["arms"][before][metric]
        if row["arms"][after].get(metric) is not None and row["arms"][before].get(metric) is not None
        else None for metric in DELTA_METRICS}} for row in paired]
    return {
        "before": before, "after": after, "case_count": len(paired),
        "excluded_case_ids": [row["case_id"] for row in rows if row not in paired],
        "metrics": {metric: _delta_stats([row[metric] for row in deltas if row[metric] is not None],
                                          [row["group_id"] for row in deltas if row[metric] is not None])
                    for metric in DELTA_METRICS},
        "case_deltas": deltas,
    }


def _aggregate(report: dict) -> None:
    rows = report["cases"]
    report["strategies"] = {}
    for arm in report["protocol"]["arms"]:
        result = {"summary": _summary(rows, arm)}
        for output, key in (("by_split", "benchmark_split"), ("by_language", "language")):
            result[output] = {value: _summary([row for row in rows if row[key] == value], arm)
                              for value in sorted({row[key] for row in rows})}
        result["by_tag"] = {tag: _summary([row for row in rows if tag in row["tags"]], arm)
                            for tag in sorted({tag for row in rows for tag in row["tags"]})}
        report["strategies"][arm] = result
        builds = [row for row in report["builds"] if row["arm"] == arm]
        ready = [row for row in builds if row["status"] == "ready"]
        result["build_summary"] = {
            "meeting_count": len(builds), "ready_count": len(ready), "error_count": len(builds) - len(ready),
            "total_child_count": sum(row["child_count"] for row in ready),
            "total_parent_count": sum(row["parent_count"] for row in ready),
            "mean_chunking_ms": mean(row["chunking_ms"] for row in ready) if ready else None,
            "total_index_build_ms": sum(row.get("index_build_ms", 0) for row in ready),
        }
    report["paired_comparisons"] = {
        name: {"changed_variable": variable, **_paired(rows, before, after),
               "by_split": {split: _paired([row for row in rows if row["benchmark_split"] == split], before, after)
                            for split in sorted({row["benchmark_split"] for row in rows})}}
        for name, (before, after, variable) in COMPARISONS.items()
    }


def _save(report: dict, output_path: Path, *, aggregate: bool = False) -> None:
    if aggregate:
        _aggregate(report)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".chunking-eval-",
                                     suffix=".json", dir=output_path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    os.replace(temporary, output_path)


def evaluate_chunking(
    dataset_path: str | Path, output_path: str | Path, settings: Settings, *, split: str = "all",
    mode: str = "bm25", semantic_backend: str = "lexical",
    progress_callback: Callable[[str], None] | None = None,
    retrieval_service: RetrievalService | None = None,
) -> dict:
    """Run the frozen return-only comparison and the parent-child 2 x 2 grid.

The lexical backend is a deterministic lexical similarity heuristic, not dense
semantic segmentation. Use ``semantic_backend='embedding'`` for that experiment.
Retrieval mode is held fixed across every arm within a run.
"""
    if split not in {"all", "dev", "test"} or mode not in {"bm25", "dense", "hybrid"}:
        raise EvaluationDatasetError("Expected split all/dev/test and mode bm25/dense/hybrid.")
    if semantic_backend not in {"lexical", "embedding"}:
        raise EvaluationDatasetError("semantic_backend must be lexical or embedding.")
    configs = _arm_configs(semantic_backend, settings.max_context_chars)
    frozen_at = datetime.now(UTC).isoformat()
    data, dataset_sha256 = _load_dataset(Path(dataset_path))
    cases = [case for case in data["cases"] if split == "all" or case["benchmark_split"] == split]
    if not cases:
        raise EvaluationDatasetError("Selected split has no cases.")
    selected_ids = {case["meeting_id"] for case in cases}
    meetings = {row["meeting_id"]: row for row in data["meetings"] if row["meeting_id"] in selected_ids}
    # Validate optional source annotations independently of the questions; no
    # expected labels or generated topic names enter MeetingInput.
    try:
        sources = {identifier: MeetingInput(title=row["title"], transcript=row["transcript"],
                                           meeting_date=row.get("meeting_date"), segments=row.get("segments", []))
                   for identifier, row in meetings.items()}
        filters = {case["case_id"]: RetrievalFilters.model_validate(case["retrieval_filters"])
                   if case.get("retrieval_filters") is not None else None for case in cases}
    except (KeyError, TypeError, ValueError):
        raise EvaluationDatasetError("Invalid meeting metadata or retrieval filter schema.") from None
    evaluation_settings = settings.model_copy(update={
        "retrieval_mode": mode, "retrieval_candidates": CANDIDATE_LIMIT,
        "retrieval_pipeline": "standard", "context_packing": "parent",
        "retrieval_fallback": False, "vector_exact": True,
    })
    evaluation_settings.data_dir.mkdir(parents=True, exist_ok=True)
    owned = retrieval_service is None
    retriever = RetrievalService(evaluation_settings) if owned else retrieval_service
    workspace = "chunk-eval-" + dataset_sha256[:16]
    progress = progress_callback or (lambda message: print(message, flush=True))
    output = Path(output_path)
    source_dir = Path(__file__).parent
    report = {
        "protocol_version": PROTOCOL_VERSION, "status": "running", "started_at": frozen_at,
        "workspace_id": workspace,
        "dataset": {"dataset_id": data.get("dataset_id"), "sha256": dataset_sha256,
                    "selected_split": split, "selected_case_count": len(cases),
                    "selected_meeting_count": len(meetings), "total_case_count": len(data["cases"]),
                    "total_meeting_count": len(data["meetings"]), "isolation_validated": True,
                    "human_verified": data.get("human_verified") is True,
                    "annotation_provenance": data.get("annotation_provenance", "unspecified"),
                    "frozen_before_retrieval_results": data.get("frozen_before_retrieval_results") is True},
        "protocol": {
            "parameters_frozen_at": frozen_at, "mode": mode, "semantic_backend": semantic_backend,
            "arms": {name: asdict(config) for name, config in configs.items()},
            "candidate_limit": CANDIDATE_LIMIT, "top_k": TOP_K,
            "max_context_chars": settings.max_context_chars, "rrf_constant": 60,
            "exact": True, "fallback": False, "query_policy": "original_question_only",
            "planned_queries": [], "parameter_tuning": "none; frozen before loading cases",
            "ranking_control": "assert identical ordered candidate IDs and scores for each child strategy",
            "parent_control": "assert identical topic parent spans across child strategies",
            "timing": "Observed retrieval includes rank and pack; excludes chunking/index build. Query embedding is prewarmed separately for vector modes; arm order is rotated by case.",
            "gold_precision": "Unique returned source characters intersecting the union of gold spans / unique returned characters; empty answerable context scores zero.",
            "redundancy": "1 - unique returned source characters / total returned characters; empty context scores zero.",
            "bootstrap": "1000 deterministic group_id block-resampling draws, seed 20260915; preserve within-meeting/series case clusters. Descriptive percentile intervals, not a population generalization claim.",
        },
        "source_sha256": {name: _sha256((source_dir / name).read_bytes()) for name in (
            "chunking_evaluation.py", "chunking.py", "hybrid_retrieval.py", "hybrid_evaluation.py",
            "retrieval.py", "parent_context.py", "metadata_filters.py", "embeddings.py",
            "vector_index.py", "schemas.py", "config.py",
        )},
        "limitations": [
            "Source-span retrieval evidence metrics are not downstream answer accuracy.",
            "Synthetic cases diagnose mechanisms and are not independent human ground truth.",
            "The existing public-corpus gold labels annotate one sufficient evidence set, not every valid passage.",
            "Gold character precision counts unannotated useful context as non-gold.",
            "Lexical segmentation is a bag-of-words topic-change heuristic; embedding segmentation must be evaluated separately.",
            "Dense and hybrid retrieval modes require separate runs; retrieval mode never changes within this grid.",
            "Abstain context occupancy is retrieval behavior, not measured refusal accuracy.",
            "Errors stay visible and are excluded from paired metric denominators.",
            "No parameter was tuned from the dev or test results of this run.",
        ],
        "embedding": None, "embedding_error": None, "builds": [], "cases": [],
    }
    hierarchies = {}
    build_errors = {}
    embedder = None
    try:
        if mode != "bm25" or semantic_backend == "embedding":
            try:
                embedder = retriever.embedder
                info = embedder.info()
                report["embedding"] = {key: info[key] for key in (
                    "provider", "model", "digest", "dimension", "fingerprint", "cache_enabled",
                ) if key in info}
            except Exception as error:
                report["embedding_error"] = type(error).__name__
        _save(report, output)
        for position, (identifier, source) in enumerate(sources.items(), start=1):
            child_hashes, parent_spans, indexes = {}, {}, {}
            for arm, config in configs.items():
                started = time.perf_counter()
                built = {"source_meeting_id": identifier, "benchmark_split": meetings[identifier]["benchmark_split"],
                         "source_sha256": meetings[identifier]["transcript_sha256"], "arm": arm}
                try:
                    hierarchy = build_hierarchy(identifier, source.transcript, config=config,
                                                segments=source.segments, embedder=embedder)
                    digest = _children_hash(hierarchy.children)
                    if config.child_strategy in child_hashes and child_hashes[config.child_strategy] != digest:
                        raise EvaluationProtocolError("Parent policy changed the indexed child representation.")
                    child_hashes[config.child_strategy] = digest
                    if config.parent_strategy == "topic" and config.overlap_turns == 0:
                        bounds = [(parent.char_start, parent.char_end) for parent in hierarchy.parents]
                        if parent_spans and bounds != parent_spans["topic"]:
                            raise EvaluationProtocolError("Child segmentation changed topic parent boundaries.")
                        parent_spans["topic"] = bounds
                    built.update({"child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                                  "children_sha256": digest,
                                  "chunking": _chunking_diagnostics(hierarchy.diagnostics),
                                  "parent_intervals_sha256": _canonical_hash(
                                      [(parent.char_start, parent.char_end) for parent in hierarchy.parents]),
                                  "chunking_ms": round((time.perf_counter() - started) * 1000, 3)})
                    if mode != "bm25":
                        if digest not in indexes:
                            indexing_started = time.perf_counter()
                            index = retriever.index.build(workspace, identifier, hierarchy.children)
                            if index.get("status") != "ready":
                                raise EvaluationProtocolError("Child index did not become ready.")
                            indexes[digest] = {key: index[key] for key in (
                                "status", "index_version", "chunk_count", "reused", "embedding_fingerprint",
                            ) if key in index}
                            built["index_build_ms"] = round((time.perf_counter() - indexing_started) * 1000, 3)
                            built["index_reused_from_arm"] = False
                        else:
                            built["index_reused_from_arm"] = True
                            built["index_build_ms"] = 0.0
                        built["index"] = indexes[digest]
                    hierarchies[identifier, arm] = hierarchy
                    built["status"] = "ready"
                except Exception as error:
                    build_errors[identifier, arm] = type(error).__name__
                    built.update({"status": "error", "error_class": type(error).__name__})
                built["build_ms"] = round((time.perf_counter() - started) * 1000, 3)
                report["builds"].append(built)
                _save(report, output)
                progress(f"Chunking evaluation: meeting {position}/{len(sources)} arm {arm} {built['status']}.")
        for position, case in enumerate(cases):
            identifier = case["meeting_id"]
            row = {"case_id": case["case_id"], "source_meeting_id": identifier,
                   "benchmark_split": case["benchmark_split"], "language": meetings[identifier]["language"],
                   "group_id": meetings[identifier]["group_id"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer",
                   "question_sha256": _sha256(case["question"]),
                   "filter_fields": sorted(case.get("retrieval_filters", {}) or {}),
                   "filters_sha256": _canonical_hash(case.get("retrieval_filters")), "arms": {}}
            if mode != "bm25":
                started = time.perf_counter()
                try:
                    if embedder is None:
                        raise EvaluationProtocolError("Query embedding provider unavailable.")
                    embedder.embed([case["question"]])
                    row["query_embedding"] = {"status": "ok"}
                except Exception as error:
                    row["query_embedding"] = {"status": "error", "error_class": type(error).__name__}
                row["query_embedding"]["observed_ms"] = round((time.perf_counter() - started) * 1000, 3)
            arm_order = list(configs)
            arm_order = arm_order[position % len(arm_order):] + arm_order[:position % len(arm_order)]
            row["arm_execution_order"] = arm_order
            rankings = {}
            for arm in arm_order:
                started = time.perf_counter()
                try:
                    if (identifier, arm) in build_errors:
                        row["arms"][arm] = {"status": "error", "stage": "build",
                                             "error_class": build_errors[identifier, arm]}
                        continue
                    if mode != "bm25" and row["query_embedding"]["status"] == "error":
                        row["arms"][arm] = {"status": "error", "stage": "query_embedding",
                                             "error_class": row["query_embedding"]["error_class"]}
                        continue
                    hierarchy = hierarchies[identifier, arm]
                    evidence, diagnostics = retriever.retrieve_hierarchy(
                        workspace, identifier, hierarchy, case["question"], [], mode=mode,
                        top_k=TOP_K, max_chars=evaluation_settings.max_context_chars,
                        filters=filters[case["case_id"]],
                    )
                    elapsed = round((time.perf_counter() - started) * 1000, 3)
                    candidates = _validate_hierarchy_result(
                        hierarchy, evidence, diagnostics, mode, identifier, sources[identifier].transcript,
                        evaluation_settings.max_context_chars, case["question"],
                    )
                    ranking_hash = _canonical_hash(diagnostics["candidate_ranks"])
                    strategy = configs[arm].child_strategy
                    if strategy in rankings and rankings[strategy] != ranking_hash:
                        raise EvaluationProtocolError("Parent policies produced different child rankings.")
                    rankings[strategy] = ranking_hash
                    row["arms"][arm] = {
                        "status": "ok", **_score(case, candidates, evidence), **_context_efficiency(case, evidence),
                        "candidate_ranking_sha256": ranking_hash,
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "observed_retrieval_ms": elapsed, "diagnostics": _safe_diagnostics(diagnostics),
                    }
                except Exception as error:
                    row["arms"][arm] = {"status": "error", "stage": "retrieval_or_protocol",
                                         "error_class": type(error).__name__,
                                         "observed_retrieval_ms": round((time.perf_counter() - started) * 1000, 3)}
            report["cases"].append(row)
            _save(report, output)
            progress(f"Chunking evaluation: case {position + 1}/{len(cases)} " +
                     " ".join(f"{arm}={row['arms'][arm]['status']}" for arm in configs) + ".")
        report["status"] = "completed" if all(
            result["status"] == "ok" for row in report["cases"] for result in row["arms"].values()
        ) else "completed_with_errors"
        report["completed_at"] = datetime.now(UTC).isoformat()
        report["embedding_stats"] = _stats(embedder)
        _save(report, output, aggregate=True)
        return report
    finally:
        if owned:
            retriever.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--split", choices=("all", "dev", "test"), default="all")
    parser.add_argument("--mode", choices=("bm25", "dense", "hybrid"), default="bm25")
    parser.add_argument("--semantic-backend", choices=("lexical", "embedding"), default="lexical")
    args = parser.parse_args()
    report = evaluate_chunking(args.dataset, args.output, Settings(), split=args.split, mode=args.mode,
                               semantic_backend=args.semantic_backend)
    print(json.dumps({"status": report["status"], "report": str(args.output)}, ensure_ascii=False))
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
