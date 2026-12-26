"""Fixed downstream regression after independent source-boundary DEV selection.

No QA label selects a chunker, query, ranker, or budget. These previously used QA
cases are regression evidence, not a new blind test. Boundary TEST must finish
before this runner opens the QA dataset. Source annotations supplied with a
meeting remain source input; no gold-derived topics enter automatic arms.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from meeting_agent.boundary_evaluation import (
    BASELINE_ID,
    SELECTION_RULE,
    _serialize_arms,
    _source_hashes,
    canonical_hash,
    default_arms,
    file_hash,
    select_dev_winner,
)
from meeting_agent.boundary_evaluation import (
    PROTOCOL_VERSION as BOUNDARY_PROTOCOL,
)
from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, build_hierarchy
from meeting_agent.chunking_evaluation import (
    _children_hash,
    _context_efficiency,
    _delta_stats,
    _safe_diagnostics,
    _save,
    _summary,
    _validate_hierarchy_result,
)
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import (
    CANDIDATE_LIMIT,
    TOP_K,
    EvaluationDatasetError,
    EvaluationProtocolError,
    _load_dataset,
    _score,
    _sha256,
    _stats,
)
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.schemas import Chunk, MeetingInput, RetrievalFilters

PROTOCOL_VERSION = "fixed-hybrid-selected-semantic-regression-v1"
MAX_CONTEXT_CHARS = 6000
CONTEXT_CHARS = 400
ARMS = ("baseline_v2", "selected_plain", "selected_context", "selected_context_overlap")
COMPARISONS = {
    "semantic_boundaries": (ARMS[0], ARMS[1], "v2 to independently selected semantic boundaries"),
    "child_index_context": (ARMS[1], ARMS[2], "source-only child search representation"),
    "dependency_overlap": (ARMS[2], ARMS[3], "dependency-driven parent return view"),
}
METRICS = (
    "context_all_evidence", "context_span_recall", "candidate_span_recall_at_20",
    "reachable_parent_all_evidence", "route_union_parent_all_evidence",
    "gold_character_precision", "context_chars", "context_redundancy",
)
FIXED_SETTINGS = {
    "retrieval_mode": "hybrid", "retrieval_pipeline": "standard",
    "retrieval_reranking": "rrf", "retrieval_candidates": CANDIDATE_LIMIT,
    "context_packing": "parent", "context_temporal": False,
    "context_use_planned_aspects": False, "retrieval_fallback": False,
    "vector_exact": True, "max_context_chars": MAX_CONTEXT_CHARS,
}


def frozen_settings(settings: Settings) -> Settings:
    return settings.model_copy(update=FIXED_SETTINGS)


def load_boundary_selection(path: Path) -> tuple[Any, dict]:
    """Authenticate the completed DEV decision and completed one-time TEST.

    DEV winner is recomputed only from the recorded independent boundary
    objective. TEST scores are checked for completeness, never used to select.
    """
    try:
        selected = json.loads(path.read_text())
        family = selected.get("configuration_family", "v3")
        arms = default_arms(family)
        grid = _serialize_arms(arms)
        if (selected["protocol_version"] != BOUNDARY_PROTOCOL
                or selected["selection_rule"] != SELECTION_RULE
                or selected["config_grid_sha256"] != canonical_hash(grid)
                or selected["source_code_sha256"] != _source_hashes(family)):
            raise EvaluationProtocolError("Frozen boundary grid or implementation changed.")
        dev_path = Path(selected["dev_report_path"])
        if file_hash(dev_path) != selected["dev_report_sha256"]:
            raise EvaluationProtocolError("Frozen boundary DEV report changed.")
        dev = json.loads(dev_path.read_text())
        if (dev["split"] != "dev" or not dev["meetings"]
                or dev.get("configuration_family", "v3") != family
                or dev["configuration_grid_sha256"] != selected["config_grid_sha256"]
                or dev["manifest_sha256"] != selected["manifest_sha256"]
                or dev["source_code_sha256"] != selected["source_code_sha256"]
                or dev["embedding_identity"] != selected["embedding_identity"]
                or set(dev["active_arms"]) != set(arms)
                or selected["winner"] != select_dev_winner(dev["summary"], arms)
                or selected["winner_config"] != grid[selected["winner"]]):
            raise EvaluationProtocolError("Selection must come from the complete boundary DEV grid.")
        _complete_boundary_report(dev, set(arms))
        if not selected.get("test_evaluation_started_at") or not selected.get("test_report_path"):
            raise EvaluationProtocolError("Finish boundary TEST before opening reused QA regression cases.")
        test_path = Path(selected["test_report_path"])
        test = json.loads(test_path.read_text())
        names = {BASELINE_ID, selected["winner"],
                 *(name for name, arm in arms.items() if arm.source_assisted)}
        if (test["split"] != "test" or not test["meetings"]
                or test.get("configuration_family", "v3") != family
                or test["manifest_sha256"] != selected["manifest_sha256"]
                or test["configuration_grid_sha256"] != selected["config_grid_sha256"]
                or test["source_code_sha256"] != selected["source_code_sha256"]
                or test["embedding_identity"] != selected["embedding_identity"]
                or set(test["active_arms"]) != names):
            raise EvaluationProtocolError("Boundary TEST report does not match frozen DEV selection.")
        _complete_boundary_report(test, names)
        dev_groups = {row["group_id"] for row in dev["meetings"]}
        if dev_groups & {row["group_id"] for row in test["meetings"]}:
            raise EvaluationProtocolError("Boundary DEV and TEST groups must be disjoint.")
        # Select from the allowlisted, hash-verified current family. Never import
        # an arbitrary builder or instantiate a type named by the artifact.
        config = arms[selected["winner"]].config
        if (config.semantic_backend != "embedding" or config.child_strategy != "semantic"
                or config.parent_strategy != "topic"):
            raise EvaluationProtocolError("Regression requires the selected embedding semantic/topic config.")
        audit = {"selection_path": str(path.resolve()), "selection_sha256": file_hash(path),
                 "configuration_family": family,
                 "selected_builder": grid[selected["winner"]]["builder"],
                 "winner": selected["winner"], "config_grid_sha256": selected["config_grid_sha256"],
                 "dev_report_sha256": selected["dev_report_sha256"],
                 "test_report_sha256": file_hash(test_path), "boundary_test_complete": True,
                 "selection_rule": selected["selection_rule"],
                 "embedding_identity": selected["embedding_identity"]}
        return config, audit
    except EvaluationProtocolError:
        raise
    except (KeyError, TypeError, ValueError, OSError):
        raise EvaluationProtocolError("Invalid or incomplete frozen boundary selection artifacts.") from None


def _complete_boundary_report(report: dict, names: set[str]) -> None:
    rows = report["meetings"]
    if (set(report["summary"]) != names
            or any(set(row["arms"]) != names for row in rows)
            or any(report["summary"][name]["meetings"] != len(rows) for name in names)
            or any("parent" not in row["arms"][name] for row in rows for name in names)):
        raise EvaluationProtocolError("Boundary selection artifacts contain an incomplete evaluation.")


def _code_hashes(family: str = "v3") -> dict[str, str]:
    root = Path(__file__).parent
    names = (
        "semantic_chunking_evaluation.py", "semantic_chunking.py", "boundary_evaluation.py",
        "chunking_evaluation.py", "chunking.py", "chunk_context.py", "chunk_transforms.py", "hybrid_retrieval.py",
        "hybrid_evaluation.py", "parent_context.py", "metadata_filters.py", "retrieval.py",
        "embeddings.py", "vector_index.py", "schemas.py", "config.py",
    )
    if family == "refined":
        names += ("refined_semantic_chunking.py",)
    return {name: file_hash(root / name) for name in names}


def _source_inventory(children: list[Chunk]) -> str:
    return canonical_hash([child.model_dump(exclude={
        "search_text", "search_context_spans", "search_context_reason",
    }) for child in children])


def _build_arms(identifier: str, source: MeetingInput, config: Any,
                embedder, include_overlap: bool, *, builder: Callable) -> dict[str, ChunkHierarchy]:
    baseline = ChunkingConfig(child_strategy="semantic", parent_strategy="topic",
                              semantic_backend="embedding", max_child_chars=900,
                              max_parent_chars=6000, similarity_threshold=.55,
                              min_semantic_chars=80, overlap_turns=0)
    v2 = build_hierarchy(identifier, source.transcript, config=baseline,
                         segments=source.segments, embedder=embedder)
    selected = builder(identifier, source.transcript, config=config,
                       segments=source.segments, embedder=embedder)
    contextual, _ = enrich_child_context(selected, max_context_chars=CONTEXT_CHARS)
    if (_source_inventory(selected.children) != _source_inventory(contextual.children)
            or selected.parents != contextual.parents):
        raise EvaluationProtocolError("Child index context changed authoritative source boundaries or metadata.")
    result = dict(zip(ARMS, (v2, selected, contextual), strict=False))
    if include_overlap:
        from meeting_agent.chunk_transforms import apply_dependency_overlap
        overlapping, _ = apply_dependency_overlap(contextual, max_context_chars=CONTEXT_CHARS)
        if _children_hash(overlapping.children) != _children_hash(contextual.children):
            raise EvaluationProtocolError("Dependency overlap changed the indexed children.")
        result[ARMS[3]] = overlapping
    return result


def _reachable_parents(hierarchy: ChunkHierarchy, children: list[Chunk]) -> list[Chunk]:
    # Exactly the parent expansion relation used by the fixed topic packer,
    # but before top_k and character truncation. This is a diagnostic upper bound.
    return [parent for parent in hierarchy.parents
            if any(parent.char_start < child.char_end and parent.char_end > child.char_start
                   for child in children)]


def _reachability(case: dict, hierarchy: ChunkHierarchy, candidates: list[Chunk],
                  diagnostics: dict, evidence: list[Chunk]) -> dict:
    by_id = {child.chunk_id: child for child in hierarchy.children}
    routes = diagnostics["query_routes"]
    union_ids = list(dict.fromkeys(identifier for route in routes
                                  for key in ("bm25_ids", "dense_ids") for identifier in route[key]))
    if any(identifier not in by_id for identifier in union_ids):
        raise EvaluationProtocolError("A retrieval route returned an unknown source child.")
    reachable = _reachable_parents(hierarchy, candidates)
    route_reachable = _reachable_parents(hierarchy, [by_id[identifier] for identifier in union_ids])
    scored = _score(case, candidates, reachable)
    route_scored = _score(case, candidates, route_reachable)
    final = _score(case, candidates, evidence)
    failure = None
    if case["expected"]["type"] == "answer" and not final["context_all_evidence"]:
        failure = ("parent_packing" if scored["context_all_evidence"] else "fusion_truncation"
                   if route_scored["context_all_evidence"] else "route_recall")
    return {
        "reachable_parent_all_evidence": scored["context_all_evidence"],
        "reachable_parent_span_recall": scored["context_span_recall"],
        "route_union_parent_all_evidence": route_scored["context_all_evidence"],
        "route_union_parent_span_recall": route_scored["context_span_recall"],
        "unbounded_reachable_parents": scored["evidence"],
        "route_union_unbounded_reachable_parents": route_scored["evidence"],
        "route_union_candidate_ids": union_ids, "failure_layer": failure,
        "context_budget_occupancy": final["context_chars"] / MAX_CONTEXT_CHARS,
        "candidate_source_spans": [{"chunk_id": child.chunk_id, "char_start": child.char_start,
                                     "char_end": child.char_end} for child in candidates],
    }


def _summaries(report: dict) -> None:
    rows = report["cases"]
    report["strategies"] = {}
    for arm in report["protocol"]["arms"]:
        summary = _summary(rows, arm)
        successful = [row for row in rows if row["arms"][arm]["status"] == "ok"]
        for label, selected in (("answerable", [row for row in successful if row["answerable"]]),
                                ("abstain", [row for row in successful if not row["answerable"]])):
            for metric in ("context_chars", "context_budget_occupancy", "reachable_parent_all_evidence",
                           "route_union_parent_all_evidence"):
                values = [row["arms"][arm][metric] for row in selected
                          if row["arms"][arm].get(metric) is not None]
                summary[f"{label}_mean_{metric}"] = mean(values) if values else None
        summary["failure_layer_counts"] = {
            layer: sum(row["arms"][arm]["failure_layer"] == layer for row in successful)
            for layer in ("parent_packing", "fusion_truncation", "route_recall")}
        report["strategies"][arm] = {"summary": summary,
            "by_split": {split: _summary([row for row in rows if row["benchmark_split"] == split], arm)
                         for split in sorted({row["benchmark_split"] for row in rows})}}
    report["paired_comparisons"] = {}
    for name, (before, after, variable) in COMPARISONS.items():
        if after not in report["protocol"]["arms"]:
            continue
        paired = [row for row in rows if all(row["arms"][arm]["status"] == "ok" for arm in (before, after))]
        deltas = [{"case_id": row["case_id"], "group_id": row["group_id"], **{
            metric: row["arms"][after][metric] - row["arms"][before][metric]
            if row["arms"][after].get(metric) is not None and row["arms"][before].get(metric) is not None
            else None for metric in METRICS}} for row in paired]
        report["paired_comparisons"][name] = {
            "before": before, "after": after, "changed_variable": variable,
            "case_count": len(paired), "case_deltas": deltas,
            "excluded_case_ids": [row["case_id"] for row in rows if row not in paired],
            "metrics": {metric: _delta_stats([row[metric] for row in deltas if row[metric] is not None],
                                             [row["group_id"] for row in deltas if row[metric] is not None])
                        for metric in METRICS}}


def evaluate_semantic_chunking(
    dataset_path: str | Path, output_path: str | Path, settings: Settings, *,
    selection_path: str | Path, split: str = "all", include_dependency_overlap: bool = True,
    progress_callback: Callable[[str], None] | None = None,
    retrieval_service: RetrievalService | None = None,
) -> dict:
    """Run fixed original-question hybrid retrieval; QA gold reaches scoring only."""
    output = Path(output_path)
    preregistration = output.with_suffix(".preregistration.json")
    if output.exists() or preregistration.exists():
        raise EvaluationProtocolError("Refusing to overwrite a regression report or preregistration.")
    if split not in {"all", "dev", "test"} or type(include_dependency_overlap) is not bool:
        raise EvaluationDatasetError("Invalid split or dependency-overlap option.")
    config, selection = load_boundary_selection(Path(selection_path))
    family = selection["configuration_family"]
    selected_builder = default_arms(family)[selection["winner"]].builder
    arm_names = list(ARMS if include_dependency_overlap else ARMS[:3])
    started_at = datetime.now(UTC).isoformat()
    protocol = {"parameters_frozen_at": started_at, "arms": arm_names,
                "configuration_family": family, "selected_builder": selection["selected_builder"],
                "selected_config": asdict(config), "baseline_config": asdict(ChunkingConfig(
                    child_strategy="semantic", parent_strategy="topic", semantic_backend="embedding")),
                "fixed_settings": FIXED_SETTINGS, "candidate_limit": CANDIDATE_LIMIT,
                "top_k": TOP_K, "max_context_chars": MAX_CONTEXT_CHARS,
                "rrf_constant": 60, "query_policy": "original_question_only", "planned_queries": [],
                "child_context_max_chars": CONTEXT_CHARS, "dependency_overlap_max_chars": CONTEXT_CHARS,
                "mode": "hybrid", "exact": True, "fallback": False, "temporal": False,
                "parameter_selection": "Independent source-boundary DEV objective only; QA is scoring-only.",
                "index_scope": "Full chosen child inventory; index reuse requires identical child representation hash.",
                "topic_input": "Only existing meeting source segments/headings; no aligned reference annotations added.",
                "unbounded_parent_metric": "All parents reachable from fused top20 or union of both top20 routes, before return limits.",
                "bootstrap": "1000 deterministic group_id block-resampling draws; descriptive, not independent population inference."}
    frozen = {"protocol_version": PROTOCOL_VERSION, "boundary_selection": selection,
              "protocol": protocol, "source_sha256": _code_hashes(family)}
    output.parent.mkdir(parents=True, exist_ok=True)
    with preregistration.open("x", encoding="utf-8") as handle:
        json.dump(frozen, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    # Deliberately the first read of QA data: all candidate selection and
    # parameter/code snapshots above must succeed before this operation.
    data, dataset_sha = _load_dataset(Path(dataset_path))
    cases = [row for row in data["cases"] if split == "all" or row["benchmark_split"] == split]
    if not cases:
        raise EvaluationDatasetError("Selected regression split contains no cases.")
    identifiers = {row["meeting_id"] for row in cases}
    meetings = {row["meeting_id"]: row for row in data["meetings"] if row["meeting_id"] in identifiers}
    sources = {identifier: MeetingInput(title=row["title"], transcript=row["transcript"],
                meeting_date=row.get("meeting_date"), segments=row.get("segments", []))
               for identifier, row in meetings.items()}
    filters = {row["case_id"]: RetrievalFilters.model_validate(row["retrieval_filters"])
               if row.get("retrieval_filters") is not None else None for row in cases}
    evaluation_settings = frozen_settings(settings)
    evaluation_settings.data_dir.mkdir(parents=True, exist_ok=True)
    owned = retrieval_service is None
    retriever = RetrievalService(evaluation_settings) if owned else retrieval_service
    if any(getattr(retriever.settings, key) != value for key, value in FIXED_SETTINGS.items()):
        raise EvaluationProtocolError("Injected retriever settings violate fixed downstream controls.")
    workspace = "semantic-eval-" + canonical_hash([dataset_sha, selection["selection_sha256"], protocol])[:20]
    report = {**frozen, "status": "running", "started_at": started_at, "workspace_id": workspace,
              "preregistration_sha256": file_hash(preregistration),
              "dataset": {"dataset_id": data.get("dataset_id"), "sha256": dataset_sha,
                          "selected_split": split, "selected_case_count": len(cases),
                          "selected_meeting_count": len(meetings), "reused_regression_not_blind": True,
                          "human_verified": data.get("human_verified") is True,
                          "annotation_provenance": data.get("annotation_provenance", "unspecified")},
              "limitations": [
                  "Previously inspected QA cases provide regression evidence, not blind generalization.",
                  "Source-span evidence coverage is not generated-answer accuracy.",
                  "Unbounded parent reachability is a diagnostic upper bound, not returned context.",
                  "Gold is one annotated sufficient set; useful unannotated context reduces gold precision.",
                  "Negative context occupancy measures actual returned text, not answer refusal accuracy.",
                  "No external answer/planner/judge model is called; embedding failures never fall back.",
                  "Source-topic assisted AMI retrieval is not part of these automatic regression arms."],
              "embedding": None, "builds": [], "cases": []}
    progress = progress_callback or (lambda message: print(message, flush=True))
    hierarchies, build_errors = {}, {}
    _save(report, output)
    try:
        embedder = retriever.embedder
        identity = embedder.info()
        if identity != selection["embedding_identity"]:
            raise EvaluationProtocolError("Retrieval embedding identity differs from boundary selection.")
        report["embedding"] = identity
        for position, (identifier, source) in enumerate(sources.items(), start=1):
            start = time.perf_counter()
            try:
                built = _build_arms(identifier, source, config, embedder, include_dependency_overlap,
                                    builder=selected_builder)
                chunking_ms = round((time.perf_counter() - start) * 1000, 3)
            except Exception as error:
                for arm in arm_names:
                    build_errors[identifier, arm] = type(error).__name__
                    report["builds"].append({"source_meeting_id": identifier, "arm": arm,
                                             "status": "error", "error_class": type(error).__name__})
                _save(report, output)
                progress(f"Semantic regression: meeting {position}/{len(sources)} chunking error.")
                continue
            indexes = {}
            for arm, hierarchy in built.items():
                start = time.perf_counter()
                item = {"source_meeting_id": identifier, "arm": arm,
                        "source_sha256": meetings[identifier]["transcript_sha256"],
                        "source_corpus": meetings[identifier].get("source_corpus", "unspecified"),
                        "source_segment_count": len(source.segments),
                        "source_topic_segment_count": sum(segment.topic is not None for segment in source.segments),
                        "topic_route": "existing_source_metadata_or_text_headings_then_inference",
                        "source_segments_sha256": canonical_hash([s.model_dump() for s in source.segments]),
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "all_arm_chunking_ms": chunking_ms, "chunking": hierarchy.diagnostics,
                        "children_sha256": _children_hash(hierarchy.children),
                        "parent_intervals_sha256": canonical_hash([(p.char_start, p.char_end) for p in hierarchy.parents])}
                try:
                    digest = item["children_sha256"]
                    if digest not in indexes:
                        index = retriever.index.build(workspace, identifier, hierarchy.children)
                        if index.get("status") != "ready":
                            raise EvaluationProtocolError("Chosen complete child inventory index is not ready.")
                        indexes[digest] = (arm, {key: index[key] for key in (
                            "status", "index_version", "chunk_count", "reused", "embedding_fingerprint") if key in index})
                    item["index_reused_from_arm"] = indexes[digest][0] if indexes[digest][0] != arm else None
                    item["index"] = indexes[digest][1]
                    item["status"] = "ready"
                    hierarchies[identifier, arm] = hierarchy
                except Exception as error:
                    build_errors[identifier, arm] = type(error).__name__
                    item.update(status="error", error_class=type(error).__name__)
                item["index_build_ms"] = round((time.perf_counter() - start) * 1000, 3)
                report["builds"].append(item)
                _save(report, output)
            progress(f"Semantic regression: meeting {position}/{len(sources)} indexed.")
        for position, case in enumerate(cases):
            identifier = case["meeting_id"]
            row = {"case_id": case["case_id"], "source_meeting_id": identifier,
                   "benchmark_split": case["benchmark_split"], "group_id": meetings[identifier]["group_id"],
                   "language": meetings[identifier]["language"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer", "question_sha256": _sha256(case["question"]),
                   "filters_sha256": canonical_hash(case.get("retrieval_filters")), "arms": {}}
            arm_order = arm_names[position % len(arm_names):] + arm_names[:position % len(arm_names)]
            row["arm_execution_order"] = arm_order
            rankings = {}
            for arm in arm_order:
                start = time.perf_counter()
                try:
                    if (identifier, arm) in build_errors:
                        row["arms"][arm] = {"status": "error", "stage": "build",
                                             "error_class": build_errors[identifier, arm]}
                        continue
                    hierarchy = hierarchies[identifier, arm]
                    evidence, diagnostics = retriever.retrieve_hierarchy(
                        workspace, identifier, hierarchy, case["question"], [], mode="hybrid",
                        top_k=TOP_K, max_chars=MAX_CONTEXT_CHARS, filters=filters[case["case_id"]])
                    if diagnostics.get("temporal_intent") is not False:
                        raise EvaluationProtocolError("Temporal expansion is forbidden in this comparison.")
                    candidates = _validate_hierarchy_result(hierarchy, evidence, diagnostics, "hybrid",
                        identifier, sources[identifier].transcript,
                        MAX_CONTEXT_CHARS, case["question"])
                    ranking_hash = canonical_hash(diagnostics["candidate_ranks"])
                    digest = _children_hash(hierarchy.children)
                    if digest in rankings and rankings[digest] != ranking_hash:
                        raise EvaluationProtocolError("Identical child representations produced different rankings.")
                    rankings[digest] = ranking_hash
                    row["arms"][arm] = {
                        "status": "ok", **_score(case, candidates, evidence), **_context_efficiency(case, evidence),
                        **_reachability(case, hierarchy, candidates, diagnostics, evidence),
                        "candidate_ranking_sha256": ranking_hash,
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "observed_retrieval_ms": round((time.perf_counter() - start) * 1000, 3),
                        "diagnostics": _safe_diagnostics(diagnostics)}
                except Exception as error:
                    row["arms"][arm] = {"status": "error", "stage": "retrieval_or_protocol",
                                         "error_class": type(error).__name__}
            report["cases"].append(row)
            _save(report, output)
            progress(f"Semantic regression: case {position + 1}/{len(cases)} " +
                     " ".join(f"{arm}={row['arms'][arm]['status']}" for arm in arm_names) + ".")
        if _code_hashes(family) != report["source_sha256"]:
            raise EvaluationProtocolError("Evaluated implementation changed during the run.")
        if file_hash(Path(selection_path)) != selection["selection_sha256"]:
            raise EvaluationProtocolError("Boundary selection changed during the run.")
        report["status"] = "completed" if all(result["status"] == "ok"
            for row in report["cases"] for result in row["arms"].values()) else "completed_with_errors"
        report["completed_at"] = datetime.now(UTC).isoformat()
        report["embedding_stats"] = _stats(embedder)
        _summaries(report)
        _save(report, output)
        return report
    except BaseException as error:
        report.update(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                      error_class=type(error).__name__)
        _save(report, output)
        raise
    finally:
        if owned:
            retriever.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--selection", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--split", choices=("all", "dev", "test"), default="all")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--without-dependency-overlap", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    if args.data_dir:
        settings = settings.model_copy(update={"data_dir": args.data_dir})
    report = evaluate_semantic_chunking(args.dataset, args.output, settings,
        selection_path=args.selection, split=args.split,
        include_dependency_overlap=not args.without_dependency_overlap)
    print(json.dumps({"status": report["status"], "report": str(args.output)}, ensure_ascii=False))
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
