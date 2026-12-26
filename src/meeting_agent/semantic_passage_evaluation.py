"""Isolate budgeted return passages from macro topic detection and child indexing.

The source-boundary-selected macro configuration stays frozen. Passage sizes
come from 6000 characters / 6 return slots, with a fixed 50% semantic allowance.
Matched macro and passage arms index identical fine children; only their parent
view changes. Existing boundary reports remain macro-topic evaluations.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.boundary_evaluation import canonical_hash, default_arms, file_hash
from meeting_agent.budget_parent_chunking import budget_config, budgetize_hierarchy
from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.chunking_evaluation import (
    _children_hash,
    _context_efficiency,
    _delta_stats,
    _safe_diagnostics,
    _save,
    _validate_hierarchy_result,
)
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import (
    CANDIDATE_LIMIT,
    TOP_K,
    EvaluationProtocolError,
    _load_dataset,
    _score,
    _sha256,
    _stats,
)
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.schemas import MeetingInput, RetrievalFilters
from meeting_agent.semantic_chunking_evaluation import (
    CONTEXT_CHARS,
    FIXED_SETTINGS,
    MAX_CONTEXT_CHARS,
    METRICS,
    _code_hashes,
    _reachability,
    _source_inventory,
    _summaries,
    frozen_settings,
    load_boundary_selection,
)

PROTOCOL_VERSION = "matched-children-budget-passage-evaluation-v1"
BASELINE = "original_v2"
MACRO = "macro_v31_originalchildren"
MATCHED = "matched_macro_finechildren"
PASSAGE = "budget_passage_finechildren"
CONTEXT = "budget_passage_context"
ARMS = (BASELINE, MACRO, MATCHED, PASSAGE, CONTEXT)
BUDGET_ARMS = (PASSAGE, CONTEXT)
COMPARISONS = {
    "macro_version": (BASELINE, MACRO, "independently selected macro/chunking implementation"),
    "fine_child_boundaries": (MACRO, MATCHED, "child boundaries with identical macro parent spans"),
    "return_granularity": (MATCHED, PASSAGE, "parent view only; identical indexed children and rankings"),
    "child_search_context": (PASSAGE, CONTEXT, "source-only search representation with identical passage parents"),
}
BUDGET_RULE = {
    "target_formula": "context_budget // top_k", "target_chars": 1000,
    "maximum_formula": "min(macro_parent_cap, target_chars + target_chars // 2)",
    "maximum_chars": 1500, "minimum_chars": 120, "context_budget": 6000, "top_k": 6,
    "other_parameters": "unchanged from boundary-DEV-selected v31 macro configuration",
}
PROFILE_RULE = ["max regression context_all_evidence_rate", "max regression context_macro_span_recall",
                "min regression mean_context_chars", "prefer passage without index context on ties"]


def _sources_sha256() -> dict:
    root = Path(__file__).parent
    return _code_hashes("refined") | {name: file_hash(root / name) for name in (
        "semantic_passage_evaluation.py", "budget_parent_chunking.py", "source_topic_chunking.py")}


def _spans(chunks) -> list[dict]:
    return [{"char_start": chunk.char_start, "char_end": chunk.char_end} for chunk in chunks]


def _build_views(identifier, source, config, embedder, builder, names):
    macro = builder(identifier, source.transcript, config=config,
                    segments=source.segments, embedder=embedder)
    canonical = _spans(macro.parents)
    fine, matched, _ = budgetize_hierarchy(macro, config=config, embedder=embedder,
                                          context_budget=MAX_CONTEXT_CHARS, top_k=TOP_K)
    if (matched.parents != macro.parents or _spans(macro.parents) != canonical
            or _children_hash(fine.children) != _children_hash(matched.children)):
        raise EvaluationProtocolError("Matched passage control changed children or canonical macro parents.")
    if any(not any(m["char_start"] <= p.char_start < p.char_end <= m["char_end"] for m in canonical)
           for p in fine.parents):
        raise EvaluationProtocolError("A return passage crosses its immutable macro topic region.")
    views = {MACRO: macro, MATCHED: matched, PASSAGE: fine}
    if CONTEXT in names:
        contextual, _ = enrich_child_context(fine, max_context_chars=CONTEXT_CHARS)
        if _source_inventory(contextual.children) != _source_inventory(fine.children) or contextual.parents != fine.parents:
            raise EvaluationProtocolError("Index context changed passage boundaries or source metadata.")
        views[CONTEXT] = contextual
    if BASELINE in names:
        views[BASELINE] = build_hierarchy(identifier, source.transcript,
            config=ChunkingConfig(semantic_backend="embedding", child_strategy="semantic", parent_strategy="topic"),
            segments=source.segments, embedder=embedder)
    return {name: views[name] for name in names}, canonical


def _aggregate(report):
    _summaries(report)  # Common evidence/negative-occupancy definitions; no old paired arms match.
    pairs = COMPARISONS if report["phase"] == "regression" else {
        "frozen_profile_holdout": (BASELINE, report["holdout_profile"]["chosen_arm"],
                                    "frozen budget profile against original v2 on new sources")}
    report["paired_comparisons"] = {}
    for name, (before, after, variable) in pairs.items():
        rows = report["cases"]
        paired = [row for row in rows if all(row["arms"][arm]["status"] == "ok" for arm in (before, after))]
        deltas = [{"case_id": row["case_id"], "group_id": row["group_id"], **{
            metric: row["arms"][after][metric] - row["arms"][before][metric]
            if row["arms"][after].get(metric) is not None and row["arms"][before].get(metric) is not None else None
            for metric in METRICS}} for row in paired]
        report["paired_comparisons"][name] = {"before": before, "after": after,
            "changed_variable": variable, "case_count": len(paired), "case_deltas": deltas,
            "excluded_case_ids": [row["case_id"] for row in rows if row not in paired],
            "metrics": {metric: _delta_stats([row[metric] for row in deltas if row[metric] is not None],
                                             [row["group_id"] for row in deltas if row[metric] is not None])
                        for metric in METRICS}}


def _choose_profile(report):
    if (report.get("status") != "completed" or report.get("phase") != "regression"
            or report.get("protocol_version") != PROTOCOL_VERSION
            or report["protocol"]["budget_rule"] != BUDGET_RULE
            or report["protocol"]["profile_selection_rule"] != PROFILE_RULE
            or report["protocol"]["arms"] != list(ARMS)):
        raise EvaluationProtocolError("A complete preregistered five-arm regression is required to freeze a profile.")
    if (len(report["cases"]) != report["dataset"]["selected_case_count"]
            or len(report["builds"]) != report["dataset"]["selected_meeting_count"] * len(ARMS)
            or any(row["status"] != "ready" for row in report["builds"])
            or any(set(row["arms"]) != set(ARMS) or any(result["status"] != "ok"
                for result in row["arms"].values()) for row in report["cases"])):
        raise EvaluationProtocolError("Profile freeze requires every preregistered build and case result.")
    for arm in BUDGET_ARMS:
        summary = report["strategies"][arm]["summary"]
        if summary["error_count"] or not summary["evaluated_answerable_count"]:
            raise EvaluationProtocolError("Budget profile selection requires complete answerable regression results.")
    return min(BUDGET_ARMS, key=lambda arm: (
        -report["strategies"][arm]["summary"]["context_all_evidence_rate"],
        -report["strategies"][arm]["summary"]["context_macro_span_recall"],
        report["strategies"][arm]["summary"]["mean_context_chars"], BUDGET_ARMS.index(arm)))


def freeze_passage_profile(regression_report_path: str | Path, profile_path: str | Path) -> dict:
    """Freeze the budget variant before any holdout source/question is opened."""
    path, output = Path(regression_report_path), Path(profile_path)
    if output.exists():
        raise EvaluationProtocolError("Refusing to overwrite a frozen passage profile.")
    report = json.loads(path.read_text())
    chosen = _choose_profile(report)
    if report["source_sha256"] != _sources_sha256():
        raise EvaluationProtocolError("Regression implementation changed before profile freeze.")
    profile = {"protocol_version": PROTOCOL_VERSION, "frozen_at": datetime.now(UTC).isoformat(),
               "chosen_arm": chosen, "selection_rule": PROFILE_RULE,
               "regression_report_path": str(path.resolve()), "regression_report_sha256": file_hash(path),
               "boundary_selection_sha256": report["boundary_selection"]["selection_sha256"],
               "source_sha256": report["source_sha256"], "embedding_identity": report["embedding"],
               "protocol_sha256": canonical_hash(report["protocol"]),
               "regression_source_inventory": report["source_inventory"], "holdout_started_at": None}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(profile, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return profile


def _load_profile(path, selection):
    try:
        profile = json.loads(path.read_text())
        report_path = Path(profile["regression_report_path"])
        if (file_hash(report_path) != profile["regression_report_sha256"]
                or profile["source_sha256"] != _sources_sha256()
                or profile["boundary_selection_sha256"] != selection["selection_sha256"]
                or profile["embedding_identity"] != selection["embedding_identity"]
                or profile["selection_rule"] != PROFILE_RULE or profile.get("holdout_started_at")):
            raise EvaluationProtocolError("Frozen profile changed, differs from this run, or already consumed holdout.")
        report = json.loads(report_path.read_text())
        if (_choose_profile(report) != profile["chosen_arm"]
                or canonical_hash(report["protocol"]) != profile["protocol_sha256"]
                or report["source_inventory"] != profile["regression_source_inventory"]):
            raise EvaluationProtocolError("Holdout profile was not selected from the declared regression objective.")
        return profile
    except EvaluationProtocolError:
        raise
    except (KeyError, TypeError, ValueError, OSError):
        raise EvaluationProtocolError("Invalid frozen passage profile.") from None


def _source_inventory_record(meetings):
    return [{"meeting_id": identifier, "group_id": row["group_id"],
             "transcript_sha256": row["transcript_sha256"]} for identifier, row in meetings.items()]


def evaluate_semantic_passages(
    dataset_path: str | Path, output_path: str | Path, settings: Settings, *,
    selection_path: str | Path, phase: str = "regression", profile_path: str | Path | None = None,
    progress_callback: Callable[[str], None] | None = None,
    retrieval_service: RetrievalService | None = None,
) -> dict:
    output = Path(output_path)
    preregistration = output.with_suffix(".preregistration.json")
    if output.exists() or preregistration.exists():
        raise EvaluationProtocolError("Refusing to overwrite a passage evaluation or preregistration.")
    if phase not in {"regression", "holdout"} or (phase == "holdout") != (profile_path is not None):
        raise EvaluationProtocolError("Holdout requires its frozen profile; regression cannot use a profile.")
    config, selection = load_boundary_selection(Path(selection_path))
    if selection["configuration_family"] != "refined":
        raise EvaluationProtocolError("Budget passages require the frozen refined macro hierarchy.")
    derived = budget_config(config, MAX_CONTEXT_CHARS, TOP_K)
    if (derived.target_parent_chars, derived.max_parent_chars, derived.min_parent_chars) != (1000, 1500, 120):
        raise EvaluationProtocolError("Macro configuration does not satisfy the fixed passage-size contract.")
    profile = _load_profile(Path(profile_path), selection) if profile_path is not None else None
    names = list(ARMS) if profile is None else [BASELINE, profile["chosen_arm"]]
    started_at = datetime.now(UTC).isoformat()
    protocol = {"parameters_frozen_at": started_at, "arms": names,
        "configuration_family": "refined", "selected_macro_config": asdict(config),
        "selected_builder": selection["selected_builder"], "passage_config": asdict(derived),
        "budget_rule": BUDGET_RULE, "profile_selection_rule": PROFILE_RULE,
        "fixed_settings": FIXED_SETTINGS, "query_policy": "original_question_only", "planned_queries": [],
        "candidate_limit": CANDIDATE_LIMIT, "top_k": TOP_K, "max_context_chars": MAX_CONTEXT_CHARS,
        "mode": "hybrid", "rrf_constant": 60, "exact": True, "fallback": False, "temporal": False,
        "child_context_max_chars": CONTEXT_CHARS,
        "matched_control": "matched_macro_finechildren and budget_passage_finechildren have identical indexed children and rankings",
        "macro_boundary_policy": "Frozen boundary-DEV winner; existing boundary TEST scores describe only the macro layer",
        "passage_policy": "Additional retrieval context layer within immutable macro regions; no chapter-boundary scoring",
        "source_topic_input": "Only existing source metadata/headings, never added reference topic annotations"}
    frozen = {"protocol_version": PROTOCOL_VERSION, "phase": phase, "boundary_selection": selection,
              "protocol": protocol, "source_sha256": _sources_sha256(),
              "holdout_profile": {"chosen_arm": profile["chosen_arm"], "sha256": file_hash(Path(profile_path)),
                                  "frozen_at": profile["frozen_at"]} if profile else None}
    output.parent.mkdir(parents=True, exist_ok=True)
    with preregistration.open("x", encoding="utf-8") as handle:
        json.dump(frozen, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    # This is the first QA read, after passage formula and optional holdout
    # choice have been frozen. Neither builder receives a question or gold.
    data, dataset_sha = _load_dataset(Path(dataset_path))
    cases = data["cases"]
    meetings = {row["meeting_id"]: row for row in data["meetings"]}
    inventory = _source_inventory_record(meetings)
    if profile:
        for field in ("meeting_id", "group_id", "transcript_sha256"):
            previous = {row[field].casefold() for row in profile["regression_source_inventory"]}
            if previous & {row[field].casefold() for row in inventory}:
                raise EvaluationProtocolError("Holdout sources must be independent of regression sources and groups.")
        # Consume the frozen profile before retrieval so changing output paths
        # cannot turn the same held-out set into a hidden tuning loop.
        profile.update(holdout_started_at=started_at, holdout_dataset_sha256=dataset_sha,
                       holdout_output_path=str(output.resolve()))
        Path(profile_path).write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n")
    sources = {identifier: MeetingInput(title=row["title"], transcript=row["transcript"],
        meeting_date=row.get("meeting_date"), segments=row.get("segments", [])) for identifier, row in meetings.items()}
    filters = {row["case_id"]: RetrievalFilters.model_validate(row["retrieval_filters"])
               if row.get("retrieval_filters") is not None else None for row in cases}
    configured = frozen_settings(settings)
    configured.data_dir.mkdir(parents=True, exist_ok=True)
    owned = retrieval_service is None
    retriever = RetrievalService(configured) if owned else retrieval_service
    if any(getattr(retriever.settings, key) != value for key, value in FIXED_SETTINGS.items()):
        raise EvaluationProtocolError("Injected retriever violates frozen downstream controls.")
    workspace = "passage-eval-" + canonical_hash([dataset_sha, selection["selection_sha256"], protocol])[:20]
    report = {**frozen, "status": "running", "started_at": started_at, "workspace_id": workspace,
        "preregistration_sha256": file_hash(preregistration), "source_inventory": inventory,
        "dataset": {"dataset_id": data.get("dataset_id"), "sha256": dataset_sha,
            "selected_case_count": len(cases), "selected_meeting_count": len(meetings),
            "reused_regression_not_blind": phase == "regression", "source_disjoint_from_regression": bool(profile),
            "human_verified": data.get("human_verified") is True,
            "annotation_provenance": data.get("annotation_provenance", "unspecified")},
        "limitations": ["Regression questions were previously inspected; this is not blind evaluation.",
            "Return passage cuts are not predictions of source chapter boundaries.",
            "Source-span coverage is not generated-answer accuracy; unannotated useful context reduces gold precision.",
            "Holdout source disjointness does not establish independent human gold verification.",
            "No planner, reranker model, answer model or fallback is used."],
        "embedding": None, "builds": [], "cases": []}
    progress = progress_callback or (lambda message: print(message, flush=True))
    hierarchies, errors = {}, {}
    _save(report, output)
    try:
        embedder = retriever.embedder
        report["embedding"] = embedder.info()
        if report["embedding"] != selection["embedding_identity"]:
            raise EvaluationProtocolError("Embedding identity changed from frozen boundary evaluation.")
        builder = default_arms("refined")[selection["winner"]].builder
        for position, (identifier, source) in enumerate(sources.items(), start=1):
            start = time.perf_counter()
            try:
                views, canonical = _build_views(identifier, source, config, embedder, builder, names)
            except Exception as error:
                for arm in names:
                    errors[identifier, arm] = type(error).__name__
                    report["builds"].append({"source_meeting_id": identifier, "arm": arm,
                                             "status": "error", "error_class": type(error).__name__})
                _save(report, output)
                progress(f"Passage {phase}: meeting {position}/{len(sources)} chunking error.")
                continue
            build_ms = round((time.perf_counter() - start) * 1000, 3)
            indexes = {}
            for arm, hierarchy in views.items():
                start = time.perf_counter()
                digest = _children_hash(hierarchy.children)
                item = {"source_meeting_id": identifier, "arm": arm, "children_sha256": digest,
                    "source_sha256": meetings[identifier]["transcript_sha256"],
                    "source_segments_sha256": canonical_hash([s.model_dump() for s in source.segments]),
                    "source_topic_segment_count": sum(s.topic is not None for s in source.segments),
                    "source_corpus": meetings[identifier].get("source_corpus", "unspecified"),
                    "topic_route": "existing_source_metadata_or_text_headings_then_inference",
                    "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                    "canonical_macro_topic_spans": _spans(hierarchy.parents) if arm == BASELINE else canonical,
                    "macro_layer": "original_v2" if arm == BASELINE else "frozen_v31",
                    "return_parent_spans": _spans(hierarchy.parents),
                    "return_layer": "budget_passage" if arm in BUDGET_ARMS else "macro_topic",
                    "chunking": hierarchy.diagnostics, "all_views_chunking_ms": build_ms,
                    "parent_intervals_sha256": canonical_hash(_spans(hierarchy.parents))}
                try:
                    if digest not in indexes:
                        index = retriever.index.build(workspace, identifier, hierarchy.children)
                        if index.get("status") != "ready":
                            raise EvaluationProtocolError("Complete child index did not become ready.")
                        indexes[digest] = (arm, {key: index[key] for key in (
                            "status", "index_version", "chunk_count", "reused", "embedding_fingerprint") if key in index})
                    item.update(status="ready", index=indexes[digest][1],
                                index_reused_from_arm=indexes[digest][0] if indexes[digest][0] != arm else None)
                    hierarchies[identifier, arm] = hierarchy
                except Exception as error:
                    errors[identifier, arm] = type(error).__name__
                    item.update(status="error", error_class=type(error).__name__)
                item["index_build_ms"] = round((time.perf_counter() - start) * 1000, 3)
                report["builds"].append(item)
                _save(report, output)
            progress(f"Passage {phase}: meeting {position}/{len(sources)} indexed.")
        for position, case in enumerate(cases):
            identifier = case["meeting_id"]
            row = {"case_id": case["case_id"], "source_meeting_id": identifier,
                "benchmark_split": case["benchmark_split"], "group_id": meetings[identifier]["group_id"],
                "language": meetings[identifier]["language"], "tags": case.get("tags", []),
                "answerable": case["expected"]["type"] == "answer", "question_sha256": _sha256(case["question"]),
                "filters_sha256": canonical_hash(case.get("retrieval_filters")), "arms": {}}
            order = names[position % len(names):] + names[:position % len(names)]
            row["arm_execution_order"] = order
            rankings = {}
            for arm in order:
                start = time.perf_counter()
                try:
                    if (identifier, arm) in errors:
                        row["arms"][arm] = {"status": "error", "stage": "build", "error_class": errors[identifier, arm]}
                        continue
                    hierarchy = hierarchies[identifier, arm]
                    evidence, diagnostics = retriever.retrieve_hierarchy(workspace, identifier, hierarchy,
                        case["question"], [], mode="hybrid", top_k=TOP_K, max_chars=MAX_CONTEXT_CHARS,
                        filters=filters[case["case_id"]])
                    if diagnostics.get("temporal_intent") is not False:
                        raise EvaluationProtocolError("Temporal context is forbidden in fixed passage evaluation.")
                    candidates = _validate_hierarchy_result(hierarchy, evidence, diagnostics, "hybrid", identifier,
                        sources[identifier].transcript, MAX_CONTEXT_CHARS, case["question"])
                    ranking = canonical_hash(diagnostics["candidate_ranks"])
                    digest = _children_hash(hierarchy.children)
                    if digest in rankings and rankings[digest] != ranking:
                        raise EvaluationProtocolError("Matched child inventories produced different ranked candidates.")
                    rankings[digest] = ranking
                    row["arms"][arm] = {"status": "ok", **_score(case, candidates, evidence),
                        **_context_efficiency(case, evidence), **_reachability(case, hierarchy, candidates, diagnostics, evidence),
                        "candidate_ranking_sha256": ranking, "child_count": len(hierarchy.children),
                        "parent_count": len(hierarchy.parents), "diagnostics": _safe_diagnostics(diagnostics),
                        "observed_retrieval_ms": round((time.perf_counter() - start) * 1000, 3)}
                except Exception as error:
                    row["arms"][arm] = {"status": "error", "stage": "retrieval_or_protocol", "error_class": type(error).__name__}
            report["cases"].append(row)
            _save(report, output)
            progress(f"Passage {phase}: case {position + 1}/{len(cases)} " +
                     " ".join(f"{arm}={row['arms'][arm]['status']}" for arm in names) + ".")
        if _sources_sha256() != report["source_sha256"] or file_hash(Path(selection_path)) != selection["selection_sha256"]:
            raise EvaluationProtocolError("Evaluated code or boundary selection changed during the run.")
        report["status"] = "completed" if all(result["status"] == "ok" for row in report["cases"]
            for result in row["arms"].values()) else "completed_with_errors"
        report["completed_at"] = datetime.now(UTC).isoformat()
        report["embedding_stats"] = _stats(embedder)
        _aggregate(report)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    evaluate = subparsers.add_parser("evaluate")
    evaluate.add_argument("dataset", type=Path)
    evaluate.add_argument("--selection", required=True, type=Path)
    evaluate.add_argument("--output", required=True, type=Path)
    evaluate.add_argument("--phase", choices=("regression", "holdout"), default="regression")
    evaluate.add_argument("--profile", type=Path)
    evaluate.add_argument("--data-dir", type=Path)
    freeze = subparsers.add_parser("freeze-profile")
    freeze.add_argument("regression_report", type=Path)
    freeze.add_argument("--profile", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "freeze-profile":
        result = freeze_passage_profile(args.regression_report, args.profile)
        print(json.dumps({"chosen_arm": result["chosen_arm"], "profile": str(args.profile)}))
        return
    settings = Settings()
    if args.data_dir:
        settings = settings.model_copy(update={"data_dir": args.data_dir})
    report = evaluate_semantic_passages(args.dataset, args.output, settings,
        selection_path=args.selection, phase=args.phase, profile_path=args.profile)
    print(json.dumps({"status": report["status"], "report": str(args.output)}))
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
