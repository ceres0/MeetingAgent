"""Freeze and compare query planning, recall depth and candidate reranking.

Every arm uses the same hierarchy and final context budget. A fusion-control arm
separates the new direct-RRF tie policy from historical two-stage fusion. Packing
always receives the original question and no planned aspects, so query/reranking
ablations cannot silently change context-selection objectives.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.chunking_evaluation import _arm_configs, _canonical_hash, _children_hash
from meeting_agent.config import Settings
from meeting_agent.evidence_packing import pack_evidence_context
from meeting_agent.hybrid_evaluation import (
    EvaluationProtocolError,
    _interval_coverage,
    _load_dataset,
    _sha256,
)
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.query_retrieval import plan_retrieval
from meeting_agent.retrieval_iteration import (
    ACCEPTANCE,
    HIERARCHY_ARMS,
    MAX_CHARS,
    TOP_K,
    ReadOnlyEmbeddingCache,
    _validate_reference,
    aggregate_iteration,
    freeze_sources,
    save_report,
    score_result,
)
from meeting_agent.schemas import MeetingInput, Plan, RetrievalFilters

PROFILE_CONFIGS = {
    "baseline": {"queries": False, "route_limit": 20, "pool_limit": 20, "reranking": "historical"},
    "fusion_control": {"queries": False, "route_limit": 20, "pool_limit": 20, "reranking": "rrf"},
    "queries_only": {"queries": True, "route_limit": 20, "pool_limit": 20, "reranking": "rrf"},
    "wider_pool_only": {"queries": False, "route_limit": 50, "pool_limit": 80, "reranking": "rrf"},
    "queries_wider": {"queries": True, "route_limit": 50, "pool_limit": 80, "reranking": "rrf"},
    "queries_wider_rerank": {"queries": True, "route_limit": 50, "pool_limit": 80, "reranking": "coverage"},
}
COMPARISONS = (
    ("baseline", "fusion_control", "fusion algorithm and tie policy only"),
    ("fusion_control", "queries_only", "question-derived queries only"),
    ("fusion_control", "wider_pool_only", "per-route recall depth and pool retention only"),
    ("queries_only", "queries_wider", "per-route recall depth and pool retention only"),
    ("wider_pool_only", "queries_wider", "question-derived queries only"),
    ("queries_wider", "queries_wider_rerank", "coverage reranking only; identical retained pool"),
    ("baseline", "queries_wider_rerank", "combined pipeline change; not a single-variable ablation"),
)


def _freeze(output: Path, protocol: dict) -> dict:
    snapshot = freeze_sources(output, protocol)
    runner = Path(__file__).resolve().parents[2] / "scripts" / "run_retrieval_pipeline_evaluation.py"
    relative = "scripts/run_retrieval_pipeline_evaluation.py"
    raw = runner.read_bytes()
    (Path(snapshot["path"]) / relative).write_bytes(raw)
    snapshot["files"][relative] = _sha256(raw)
    snapshot["manifest_sha256"] = _canonical_hash(snapshot["files"])
    (output.with_suffix("") / "preregistration.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return snapshot


def _safe_planning(plan: Plan, diagnostics: dict, elapsed: float) -> dict:
    fields = ("planner_version", "requested_backend", "actual_backend", "fallback", "fallback_reason",
              "question_only", "error_class", "error_type", "clause_count", "query_truncation_count",
              "aspect_truncation_count", "omitted_aspect_count", "backend", "model")
    return {"plan_sha256": _canonical_hash(plan.model_dump()),
            "queries_sha256": [_sha256(query) for query in plan.queries],
            "aspects_sha256": [_sha256(aspect) for aspect in plan.aspects],
            "query_count": len(plan.queries), "aspect_count": len(plan.aspects),
            "observed_planning_ms": round(elapsed, 3),
            "diagnostics": {key: diagnostics[key] for key in fields if key in diagnostics}}


def _safe_retrieval(diagnostics: dict) -> dict:
    fields = ("strategy_version", "profile", "requested_mode", "actual_mode", "fallback", "exact",
              "candidate_limit", "route_candidate_limit", "pool_candidate_limit", "candidate_ids",
              "rerank_version", "strategy", "pool_candidate_ids", "raw_unique_candidate_count",
              "selected_parent_count", "support_method", "metadata_only_fallback", "candidate_route",
              "eligible_child_count", "retrieval_ms")
    result = {key: diagnostics[key] for key in fields if key in diagnostics}
    for field in ("retrieval_aspects", "packing_aspects"):
        if field in diagnostics:
            result[field + "_sha256"] = [_sha256(value) for value in diagnostics[field]]
    result["candidate_ranks"] = [{key: row[key] for key in ("chunk_id", "rank", "score", "rerank_score",
                                    "parent_ids", "aspect_ids", "aspect_support", "query_provenance") if key in row}
                                  for row in diagnostics["candidate_ranks"]]
    route_fields = ("query_index", "source", "weight", "rrf_weight", "bm25_ids", "dense_ids", "bm25_count", "dense_count")
    result["query_routes"] = [{"query_sha256": _sha256(row["query"]),
                                **{key: row[key] for key in route_fields if key in row}}
                               for row in diagnostics.get("query_routes", [])]
    return result


def _validate_retrieval(diagnostics: dict, question: str, plan: Plan, profile: dict) -> None:
    if (diagnostics.get("fallback") is not False or diagnostics.get("exact") is not True
            or diagnostics.get("actual_mode") != "hybrid" or diagnostics.get("requested_mode") != "hybrid"
            or diagnostics.get("candidate_limit") != 20 or diagnostics.get("metadata_only_fallback") is True):
        raise EvaluationProtocolError("Pipeline violated exact hybrid no-fallback controls")
    routes = diagnostics.get("query_routes", [])
    expected = list(dict.fromkeys([question, *(plan.queries if profile["queries"] else [])]))
    actual = [row["query"] for row in routes]
    if profile["reranking"] == "historical":
        if actual != [question]:
            raise EvaluationProtocolError("Historical baseline changed its original query")
    else:
        # The production normalizer deduplicates punctuation/case equivalents;
        # verify every actual route derives from an allowed question-only input.
        from meeting_agent.query_retrieval import _query_key
        expected_keys = {_query_key(query) for query in expected}
        actual_keys = [_query_key(query) for query in actual]
        if (not actual_keys or actual_keys[0] != _query_key(question)
                or set(actual_keys) != expected_keys or len(actual_keys) != len(set(actual_keys))
                or diagnostics.get("route_candidate_limit") != profile["route_limit"]
                or diagnostics.get("pool_candidate_limit") != profile["pool_limit"]
                or diagnostics.get("strategy") != profile["reranking"]):
            raise EvaluationProtocolError("Enhanced arm changed its preregistered routes or candidate limits")
    candidates = diagnostics["candidate_ranks"]
    if diagnostics.get("candidate_ids") != [row["chunk_id"] for row in candidates]:
        raise EvaluationProtocolError("Candidate order does not match returned ranks")
    pool = diagnostics.get("pool_candidate_ids", diagnostics["candidate_ids"])
    if len(pool) > profile["pool_limit"] or len(pool) != len(set(pool)):
        raise EvaluationProtocolError("Candidate pool differs from its preregistered cap")


def _pool_scores(case: dict, hierarchy, diagnostics: dict, filters: RetrievalFilters | None = None) -> dict:
    children = {child.chunk_id: child for child in hierarchy.children}
    ids = diagnostics.get("pool_candidate_ids", diagnostics["candidate_ids"])
    eligible_ids = {child.chunk_id for child in filter_chunks(hierarchy.children, filters)}
    if any(identifier not in eligible_ids for identifier in ids):
        raise EvaluationProtocolError("Pool contains a non-source or filtered-out candidate")
    if not set(diagnostics["candidate_ids"]) <= set(ids):
        raise EvaluationProtocolError("Final candidates are outside the declared pool")
    pool = [children[identifier] for identifier in ids]
    parents = [parent for parent in hierarchy.parents if any(
        child.char_start < parent.char_end and child.char_end > parent.char_start for child in pool)]
    gold = case["expected"]["gold_spans"]
    return {"pool_candidate_count": len(pool), "pool_parent_count": len(parents),
            "pool_candidate_all_evidence": all(_interval_coverage(span["char_start"], span["char_end"], pool)["complete"] for span in gold) if gold else None,
            "pool_parent_all_evidence": all(_interval_coverage(span["char_start"], span["char_end"], parents)["complete"] for span in gold) if gold else None}


def evaluate_pipeline_round(
    dataset_path: str | Path, output_path: str | Path, settings: Settings, *,
    baseline_report_path: str | Path | None = None, cache_path: str | Path | None = None,
    packing_policy: str = "coalesced", temporal: bool = False,
    baseline_packing_policy: str | None = None,
    hierarchy_arms: tuple[str, ...] = HIERARCHY_ARMS,
    profiles: tuple[str, ...] = tuple(PROFILE_CONFIGS), plans_path: str | Path | None = None,
    phase: str = "regression", dialogue_guard: bool = False,
    holdout_audit_path: str | Path | None = None, retrieval_service: RetrievalService | None = None,
    hierarchy_embedder: Any = None, progress_callback: Callable[[str], None] | None = None,
) -> dict:
    """Run controlled stage 2 or one preselected two-arm fresh-source check.

    A supplied plans JSON must contain dataset_sha256, backend and a cases list
    of case_id, question_sha256, plan (Plan schema), optional diagnostics. No
    model is called by this runner. Omit plans_path for deterministic clauses.
    """
    if (not profiles or len(set(profiles)) != len(profiles) or any(name not in PROFILE_CONFIGS for name in profiles)
            or ("baseline" not in profiles and not dialogue_guard) or not hierarchy_arms
            or len(set(hierarchy_arms)) != len(hierarchy_arms)
            or any(name not in HIERARCHY_ARMS for name in hierarchy_arms)
            or phase not in {"regression", "holdout"}
            or packing_policy not in {"parent", "coalesced", "coverage"}
            or baseline_packing_policy not in {None, "parent", "coalesced", "coverage"}):
        raise ValueError("Invalid frozen pipeline profile or packing policy")
    if phase == "holdout" and (len(profiles) != 2 or len(hierarchy_arms) != 1
                               or "baseline" not in profiles or baseline_report_path is not None):
        raise ValueError("Holdout runs must compare exactly two actual arms: two profiles and one hierarchy")
    if phase == "holdout" and holdout_audit_path is None:
        raise ValueError("Holdout requires its separately frozen source-isolation audit")
    if phase == "regression" and baseline_packing_policy not in {None, packing_policy}:
        raise ValueError("Regression arms must keep the same packing policy")
    if phase == "regression" and baseline_report_path is None:
        raise ValueError("Regression stage requires its historical report")
    output = Path(output_path).resolve()
    input_hashes = {"dataset_sha256": _sha256(Path(dataset_path).read_bytes())}
    if baseline_report_path is not None:
        input_hashes["baseline_report_sha256"] = _sha256(Path(baseline_report_path).read_bytes())
    if holdout_audit_path is not None:
        input_hashes["holdout_audit_sha256"] = _sha256(Path(holdout_audit_path).read_bytes())
    if plans_path is not None:
        input_hashes["plans_sha256"] = _sha256(Path(plans_path).read_bytes())
    configs = {name: _arm_configs("embedding", MAX_CHARS)[name] for name in hierarchy_arms}
    arms = [f"{hierarchy}/{profile}" for hierarchy in hierarchy_arms for profile in profiles]
    comparisons = {f"{hierarchy}/{before}_to_{after}": (f"{hierarchy}/{before}", f"{hierarchy}/{after}")
                   for hierarchy in hierarchy_arms for before, after, _ in COMPARISONS
                   if before in profiles and after in profiles}
    if len(profiles) == 2 and not comparisons:
        before, after = "baseline", next(name for name in profiles if name != "baseline")
        comparisons = {f"{hierarchy}/{before}_to_{after}": (f"{hierarchy}/{before}", f"{hierarchy}/{after}") for hierarchy in hierarchy_arms}
    protocol = {"stage": 3 if dialogue_guard and phase != "holdout" else 2, "phase": phase, "arms": arms, "comparisons": comparisons,
                "profile_configs": {name: PROFILE_CONFIGS[name] for name in profiles},
                "changed_variables": {f"{before}_to_{after}": variable for before, after, variable in COMPARISONS if before in profiles and after in profiles},
                "hierarchy_configs": {name: asdict(config) for name, config in configs.items()},
                "dialogue_guard": dialogue_guard,
                "guarded_hierarchy_configs": {name: asdict(replace(config, protect_dialogue_pairs=True)) for name, config in configs.items()} if dialogue_guard else {},
                "guard_applies_to": "non-baseline profiles only; baseline geometry remains unchanged",
                "boundary_intervention": "Changing parent boundaries may also change parent-aware reranking; child representations remain frozen" if dialogue_guard else "none",
                "candidate_limit": 20, "top_k": TOP_K, "max_context_chars": MAX_CHARS,
                "packing_policy": packing_policy, "baseline_packing_policy": baseline_packing_policy or packing_policy,
                "temporal": temporal, "packing_aspects": "none in every arm; fixed original-question objective",
                "rrf_constant": 60, "exact": True, "fallback": False,
                "planner": "supplied frozen plans" if plans_path else "deterministic question clauses; no model",
                "inputs_frozen_before_loading_labels": input_hashes, "acceptance": ACCEPTANCE,
                "data_role": "new-source one-shot holdout; agent-authored/source-checked" if phase == "holdout" else "known regression; both historical dev and test seen",
                "parameter_tuning": "Frozen before this run; regression policies informed by prior known-case failures. Never tune from this holdout.",
                "timing": "Query embeddings prewarmed. Observed wall time includes service retrieval/packing plus fixed-objective repacking, excludes build/planning/scoring. Rotated arm order; not a production latency estimate.",
                "bootstrap": "1000 deterministic group_id block draws; seed 20260915; descriptive only.",
                "injected_retriever": retrieval_service is not None,
                "hypotheses": {"query_decomposition": "Explicit question aspects may recover distant evidence; unresolved references remain a limitation.",
                               "wider_recall": "50 candidates per modality/query and an 80-item fused pool preserve evidence discarded at depth 20.",
                               "coverage_reranking": "An unchanged 80-item pool with aspect and parent diversity may improve its final 20 candidates."}}
    if baseline_packing_policy and baseline_packing_policy != packing_policy:
        protocol["changed_variables"] = {name: "combined pipeline and context packing change; not a single-variable ablation"
                                         for name in protocol["changed_variables"]}
    if phase == "holdout":
        protocol["holdout_isolation"] = "Validated against the supplied frozen audit; historical-file scan is recorded by that audit, not independently repeated by this runner"
        protocol["one_shot_scope"] = "Preregistered usage restriction; output overwrite is blocked, but reruns under different output paths are not automatically prohibited"
    snapshot = _freeze(output, protocol)
    report = {"protocol_version": "retrieval-pipeline-iteration-v1", "status": "running", "protocol": protocol,
              "source_snapshot": snapshot, "started_at": snapshot["frozen_at"], "builds": [], "cases": [],
              "limitations": ["Evidence-span recall is not answer accuracy or measured refusal behavior.",
                              "One annotated sufficient evidence set may omit equivalent passages.",
                              "Deterministic question clauses do not resolve pronouns or provide model-based semantic query rewrites.",
                              "The extra fusion-control arm separates fusion/tie changes from query/recall interventions.",
                              "Pool-parent coverage is an unconstrained reachability upper bound, not a deployable result.",
                              "Fresh-source labels are agent-authored/source-checked, not human-verified ground truth.",
                              "Small clustered samples do not support population generalization or significance claims."]}
    progress = progress_callback or (lambda message: print(message, flush=True))
    owned = retrieval_service is None
    retriever = retrieval_service
    owned_cache = None
    original_settings = None
    try:
        data, dataset_hash = _load_dataset(Path(dataset_path))
        if dataset_hash != input_hashes["dataset_sha256"]:
            raise EvaluationProtocolError("Dataset changed after protocol freeze")
        reference, reference_cases, builds = None, {}, {}
        if baseline_report_path:
            raw = Path(baseline_report_path).read_bytes()
            if _sha256(raw) != input_hashes["baseline_report_sha256"]:
                raise EvaluationProtocolError("Historical report changed after protocol freeze")
            reference = json.loads(raw)
            _validate_reference(reference, data, dataset_hash)
            if any(asdict(ChunkingConfig(**reference["protocol"]["arms"][name])) != asdict(config) for name, config in configs.items()):
                raise EvaluationProtocolError("Historical parent geometry differs from preregistration")
            reference_cases = {row["case_id"]: row for row in reference["cases"]}
            builds = {(row["source_meeting_id"], row["arm"]): row for row in reference["builds"]}
            report["baseline_report"] = {"path": str(Path(baseline_report_path).resolve()), "sha256": _sha256(raw)}
        if holdout_audit_path is not None:
            raw_audit = Path(holdout_audit_path).read_bytes()
            audit = json.loads(raw_audit)
            audit_sources = {(item["meeting_id"], item["group_id"], item["transcript_sha256"]) for item in audit.get("source_selection", [])}
            actual_sources = {(item["meeting_id"], item["group_id"], item["transcript_sha256"]) for item in data["meetings"]}
            overlap_fields = ("known_prior_overlap_counts", "supplemental_selected_overlap_counts")
            if (_sha256(raw_audit) != input_hashes["holdout_audit_sha256"] or audit.get("dataset_sha256") != dataset_hash
                    or audit.get("frozen_before_retrieval_results") is not True
                    or audit.get("question_author_read_retrieval_results") is not False
                    or audit_sources != actual_sources
                    or any(not audit.get(field) or any(value != 0 for value in audit[field].values()) for field in overlap_fields)):
                raise EvaluationProtocolError("Holdout audit is not a matching frozen source-isolation record")
            report["holdout_audit"] = {"path": str(Path(holdout_audit_path).resolve()), "sha256": _sha256(raw_audit),
                **{key: audit[key] for key in ("dataset_id", "dataset_sha256", "frozen_at", "annotation_provenance",
                    "human_verified", "frozen_before_retrieval_results", "question_author_read_retrieval_results",
                    "known_prior_overlap_counts", "supplemental_selected_overlap_counts", "total_known_history_scan_file_count") if key in audit}}
        report["dataset"] = {"dataset_id": data.get("dataset_id"), "sha256": dataset_hash,
                             "case_count": len(data["cases"]), "meeting_count": len(data["meetings"]),
                             "human_verified": data.get("human_verified") is True,
                             "annotation_provenance": data.get("annotation_provenance", "unspecified"),
                             "role": protocol["data_role"]}
        base_settings = settings.model_copy(update={"retrieval_mode": "hybrid", "retrieval_fallback": False,
            "retrieval_candidates": 20, "vector_exact": True, "context_packing": packing_policy,
            "context_temporal": temporal, "max_context_chars": MAX_CHARS})
        base_settings.data_dir.mkdir(parents=True, exist_ok=True)
        if retriever is None:
            retriever = RetrievalService(base_settings)
        original_settings = retriever.settings
        retriever.settings = base_settings
        info = retriever.embedder.info()
        report["embedding"] = {key: info[key] for key in ("provider", "model", "digest", "dimension", "fingerprint", "cache_enabled") if key in info}
        if reference and any(info.get(key) != reference["embedding"].get(key) for key in ("fingerprint", "dimension")):
            raise EvaluationProtocolError("Live retrieval embedding identity changed from the historical cache")
        if hierarchy_embedder is None:
            if cache_path is not None and reference is not None:
                owned_cache = ReadOnlyEmbeddingCache(cache_path, info["fingerprint"], info["dimension"])
                hierarchy_embedder = owned_cache
            else:
                hierarchy_embedder = retriever.embedder
        workspace = "chunk-eval-" + dataset_hash[:16]
        report["workspace_id"] = workspace
        source_rows = {row["meeting_id"]: row for row in data["meetings"]}
        hierarchies, indexed = {}, set()
        for identifier, source in source_rows.items():
            meeting = MeetingInput(title=source["title"], transcript=source["transcript"], segments=source.get("segments", []))
            for arm, config in configs.items():
                started = time.perf_counter()
                base_hierarchy = build_hierarchy(identifier, meeting.transcript, config=config,
                                                 segments=meeting.segments, embedder=hierarchy_embedder)
                original_child_hash = _children_hash(base_hierarchy.children)
                original_parent_hash = _canonical_hash([(parent.char_start, parent.char_end) for parent in base_hierarchy.parents])
                if reference:
                    old = builds[identifier, arm]
                    if (original_child_hash != old["children_sha256"] or original_parent_hash != old["parent_intervals_sha256"]
                            or source["transcript_sha256"] != old["source_sha256"] or old["status"] != "ready"):
                        raise EvaluationProtocolError("Historical source hierarchy did not reproduce")
                variants = {"base": base_hierarchy}
                build_times = {"base": (time.perf_counter() - started) * 1000}
                if dialogue_guard:
                    guard_started = time.perf_counter()
                    variants["guarded"] = build_hierarchy(identifier, meeting.transcript,
                        config=replace(config, protect_dialogue_pairs=True), segments=meeting.segments, embedder=hierarchy_embedder)
                    build_times["guarded"] = (time.perf_counter() - guard_started) * 1000
                for geometry, hierarchy in variants.items():
                    child_hash = _children_hash(hierarchy.children)
                    parent_bounds = [(parent.char_start, parent.char_end) for parent in hierarchy.parents]
                    parent_hash = _canonical_hash(parent_bounds)
                    if child_hash != original_child_hash:
                        raise EvaluationProtocolError("Dialogue parent guard changed indexed child representations")
                    built = {"meeting_id": identifier, "arm": arm, "hierarchy_variant": geometry,
                             "children_sha256": child_hash, "parent_intervals_sha256": parent_hash,
                             "original_parent_intervals_sha256": original_parent_hash,
                             "parent_geometry_changed": parent_hash != original_parent_hash,
                             "source_sha256": source["transcript_sha256"],
                             "observed_chunking_ms": round(build_times[geometry], 3)}
                    if dialogue_guard:
                        built["parent_intervals"] = parent_bounds
                        built["boundary_diagnostics"] = {key: hierarchy.diagnostics[key] for key in (
                            "dialogue_boundary_policy", "protected_dialogue_boundary_count", "explicit_topic_boundaries",
                            "inferred_topic_boundaries", "parent_cap_splits", "child_count", "parent_count") if key in hierarchy.diagnostics}
                    if (identifier, child_hash) not in indexed:
                        index_started = time.perf_counter()
                        index = retriever.index.build(workspace, identifier, hierarchy.children)
                        if index.get("status") != "ready":
                            raise EvaluationProtocolError("Source child index did not become ready")
                        built["index"] = {key: index[key] for key in ("status", "reused", "index_version", "embedding_fingerprint") if key in index}
                        built["observed_index_build_ms"] = round((time.perf_counter() - index_started) * 1000, 3)
                        indexed.add((identifier, child_hash))
                    built["status"] = "verified" if reference else "ready"
                    report["builds"].append(built)
                    hierarchies[identifier, arm, geometry] = hierarchy
            save_report(report, output)
            progress(f"Stage 2 {phase}: prepared and indexed {identifier}.")
        frozen_plan_rows = {}
        if plans_path:
            raw = Path(plans_path).read_bytes()
            if _sha256(raw) != input_hashes["plans_sha256"]:
                raise EvaluationProtocolError("Frozen plans changed after protocol freeze")
            planned = json.loads(raw)
            if planned.get("dataset_sha256") != dataset_hash or not isinstance(planned.get("backend"), str):
                raise EvaluationProtocolError("Frozen plan dataset or backend is missing")
            frozen_plan_rows = {row["case_id"]: row for row in planned["cases"]}
            if set(frozen_plan_rows) != {case["case_id"] for case in data["cases"]}:
                raise EvaluationProtocolError("Frozen plans do not cover the complete dataset")
            report["frozen_plans"] = {"sha256": _sha256(raw), "backend": planned["backend"]}
        plans, plan_details = {}, {}
        # Freeze all question-only plans before any ranking outcomes are scored.
        for case in data["cases"]:
            started = time.perf_counter()
            if plans_path:
                item = frozen_plan_rows[case["case_id"]]
                if item["question_sha256"] != _sha256(case["question"]):
                    raise EvaluationProtocolError("Frozen plan question changed")
                plan = Plan.model_validate(item["plan"])
                diagnostics = {"actual_backend": planned["backend"], "question_only": True,
                               **item.get("diagnostics", {})}
            else:
                plan, diagnostics = plan_retrieval(case["question"], planner=None)
            plans[case["case_id"]] = plan
            plan_details[case["case_id"]] = _safe_planning(plan, diagnostics, (time.perf_counter() - started) * 1000)
        report["planning_manifest_sha256"] = _canonical_hash(plan_details)
        report["planning_completed_before_retrieval_at"] = datetime.now(UTC).isoformat()
        save_report(report, output)
        for position, case in enumerate(data["cases"]):
            source = source_rows[case["meeting_id"]]
            plan = plans[case["case_id"]]
            old = reference_cases.get(case["case_id"])
            if old and (_sha256(case["question"]) != old["question_sha256"]
                        or _canonical_hash(case.get("retrieval_filters")) != old["filters_sha256"]):
                raise EvaluationProtocolError("Historical question or filter changed")
            filters = RetrievalFilters.model_validate(case["retrieval_filters"]) if case.get("retrieval_filters") else None
            row = {"case_id": case["case_id"], "source_meeting_id": case["meeting_id"],
                   "group_id": source["group_id"], "benchmark_split": case["benchmark_split"],
                   "language": source["language"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer", "question_sha256": _sha256(case["question"]),
                   "filters_sha256": _canonical_hash(case.get("retrieval_filters")),
                   "planning": plan_details[case["case_id"]], "arms": {}}
            started = time.perf_counter()
            try:
                retriever.embedder.embed(list(dict.fromkeys([case["question"], *plan.queries])))
                row["query_prewarm"] = {"status": "ok", "observed_ms": round((time.perf_counter() - started) * 1000, 3)}
            except Exception as error:
                row["query_prewarm"] = {"status": "error", "error_class": type(error).__name__}
            for hierarchy_name in hierarchy_arms:
                order = list(profiles)
                order = order[position % len(order):] + order[:position % len(order)]
                outputs = {}
                for profile_name in order:
                    key, profile = f"{hierarchy_name}/{profile_name}", PROFILE_CONFIGS[profile_name]
                    geometry = "guarded" if dialogue_guard and profile_name != "baseline" else "base"
                    hierarchy = hierarchies[case["meeting_id"], hierarchy_name, geometry]
                    if row["query_prewarm"]["status"] != "ok":
                        row["arms"][key] = {"status": "error", "stage": "query_prewarm", "error_class": row["query_prewarm"]["error_class"]}
                        continue
                    started = time.perf_counter()
                    try:
                        retriever.settings = base_settings.model_copy(update={
                            "retrieval_route_candidates": profile["route_limit"],
                            "retrieval_pool_candidates": profile["pool_limit"],
                            "retrieval_reranking": "rrf" if profile["reranking"] == "historical" else profile["reranking"]})
                        if profile["reranking"] == "historical":
                            _, diagnostic = retriever.retrieve_hierarchy(workspace, case["meeting_id"], hierarchy,
                                case["question"], [], mode="hybrid", filters=filters, top_k=TOP_K, max_chars=MAX_CHARS)
                        else:
                            _, diagnostic = retriever.retrieve_aspects(workspace, case["meeting_id"], hierarchy,
                                case["question"], plan.queries if profile["queries"] else [case["question"]],
                                mode="hybrid", aspects=plan.aspects, filters=filters, top_k=TOP_K, max_chars=MAX_CHARS)
                        _validate_retrieval(diagnostic, case["question"], plan, profile)
                        ranks = diagnostic["candidate_ranks"]
                        if profile_name == "baseline" and old:
                            historical = old["arms"][hierarchy_name]
                            if _canonical_hash(ranks) != historical["candidate_ranking_sha256"]:
                                raise EvaluationProtocolError("Historical exact candidate rankings did not replay")
                        policy = (baseline_packing_policy or packing_policy) if profile_name == "baseline" else packing_policy
                        if policy == "parent":
                            evidence, packing = pack_parent_context(hierarchy, ranks, case["question"], top_k=TOP_K, max_chars=MAX_CHARS)
                        else:
                            evidence, packing = pack_evidence_context(hierarchy, ranks, case["question"], top_k=TOP_K,
                                                                     max_chars=MAX_CHARS, aspects=None, temporal=temporal, policy=policy)
                        outputs[profile_name] = evidence, packing, diagnostic, (time.perf_counter() - started) * 1000
                    except Exception as error:
                        row["arms"][key] = {"status": "error", "stage": "retrieval_or_protocol", "error_class": type(error).__name__}
                # All rank+pack outputs exist before any arm sees gold.
                for profile_name, (evidence, packing, diagnostic, elapsed) in outputs.items():
                    key = f"{hierarchy_name}/{profile_name}"
                    try:
                        geometry = "guarded" if dialogue_guard and profile_name != "baseline" else "base"
                        hierarchy = hierarchies[case["meeting_id"], hierarchy_name, geometry]
                        result = score_result(case, hierarchy, diagnostic["candidate_ranks"], evidence,
                                              packing=packing, elapsed_ms=elapsed, filters=filters)
                        result["diagnostics"] = _safe_retrieval(diagnostic)
                        result.update(_pool_scores(case, hierarchy, diagnostic, filters))
                        result["hierarchy_variant"] = geometry
                        row["arms"][key] = result
                    except Exception as error:
                        row["arms"][key] = {"status": "error", "stage": "scoring_or_protocol", "error_class": type(error).__name__}
                if all(name in outputs for name in ("queries_wider", "queries_wider_rerank")):
                    if outputs["queries_wider"][2]["pool_candidate_ids"] != outputs["queries_wider_rerank"][2]["pool_candidate_ids"]:
                        raise EvaluationProtocolError("Reranking comparison changed its retained candidate pool")
            report["cases"].append(row)
            save_report(report, output)
            progress(f"Stage 2 {phase}: case {position + 1}/{len(data['cases'])}; "
                     f"{sum(value['status'] == 'ok' for value in row['arms'].values())}/{len(arms)} valid arms.")
        aggregate_iteration(report)
        # Shared helper's packing label is too narrow for these observed timings.
        for summary in report["strategies"].values():
            summary["mean_observed_harness_ms"] = summary.pop("mean_observed_packing_ms")
        report["status"] = "completed" if all(value["status"] == "ok" for row in report["cases"] for value in row["arms"].values()) else "completed_with_errors"
        report["completed_at"] = datetime.now(UTC).isoformat()
        if hasattr(retriever.embedder, "stats"):
            report["embedding_stats"] = retriever.embedder.stats()
        if owned_cache is not None:
            report["hierarchy_cache"] = owned_cache.identity()
        report["historical_rank_replay_verified_count"] = sum(value["status"] == "ok" for row in report["cases"] for key, value in row["arms"].items() if key.endswith("/baseline")) if reference else None
        save_report(report, output)
        return report
    except Exception as error:
        report.update(status="failed", error_class=type(error).__name__, completed_at=datetime.now(UTC).isoformat())
        save_report(report, output)
        raise
    finally:
        if owned_cache is not None:
            owned_cache.close()
        if retriever is not None:
            if original_settings is not None:
                retriever.settings = original_settings
            if owned:
                retriever.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--plans", type=Path)
    parser.add_argument("--phase", choices=("regression", "holdout"), default="regression")
    parser.add_argument("--packing-policy", choices=("parent", "coalesced", "coverage"), required=True)
    parser.add_argument("--baseline-packing-policy", choices=("parent", "coalesced", "coverage"))
    parser.add_argument("--temporal", action="store_true")
    parser.add_argument("--dialogue-guard", action="store_true")
    parser.add_argument("--holdout-audit", type=Path)
    parser.add_argument("--hierarchies", nargs="+", choices=HIERARCHY_ARMS, default=list(HIERARCHY_ARMS))
    parser.add_argument("--profiles", nargs="+", choices=tuple(PROFILE_CONFIGS), default=list(PROFILE_CONFIGS))
    parser.add_argument("--data-dir", type=Path, default=Path("runtime/chunking-evaluation"))
    args = parser.parse_args()
    report = evaluate_pipeline_round(args.dataset, args.output, Settings(data_dir=args.data_dir),
        baseline_report_path=args.baseline, cache_path=args.cache, packing_policy=args.packing_policy,
        baseline_packing_policy=args.baseline_packing_policy, temporal=args.temporal,
        hierarchy_arms=tuple(args.hierarchies), profiles=tuple(args.profiles), plans_path=args.plans, phase=args.phase,
        dialogue_guard=args.dialogue_guard, holdout_audit_path=args.holdout_audit)
    print(json.dumps({"status": report["status"], "report": str(args.output)}, ensure_ascii=False))
    if report["status"] != "completed":
        raise SystemExit(1)
