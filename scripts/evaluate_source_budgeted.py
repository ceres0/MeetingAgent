"""Budget-derived source passages with a matched-child return-granularity control.

prepare snapshots code and exact source annotations before any query is run.
execute must use that snapshot. No automatic boundary selection, QA rewriting,
planner, answer model, or external service participates in this comparison.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import shutil
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from urllib.parse import urlparse

from meeting_agent.ami_topics import align_ami_topics
from meeting_agent.boundary_evaluation import (
    _serialize_arms,
    default_arms,
    select_dev_winner,
)
from meeting_agent.budget_parent_chunking import (
    budget_config,
    build_budgeted_source_hierarchy,
    matched_coarse_parent_view,
)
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
    EvaluationProtocolError,
    _load_dataset,
    _score,
    _stats,
)
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import RetrievalFilters, TranscriptSegment
from meeting_agent.source_topic_chunking import build_source_refined_hierarchy

PROTOCOL = "public-ami-budget-passage-matched-children-v1"
ARMS = ("source_refined_v31", "matched_coarse_finechildren", "budget_passages_finechildren")
BUDGET_RULE = "target=context_budget//top_k; maximum=min(logical_cap,target+target//2)"
FIXED_SETTINGS = {
    "provider": "fake", "retrieval_mode": "hybrid", "retrieval_pipeline": "standard",
    "retrieval_reranking": "rrf", "retrieval_candidates": 20,
    "context_packing": "parent", "context_temporal": False,
    "context_use_planned_aspects": False, "retrieval_fallback": False,
    "vector_exact": True, "max_context_chars": 6000,
}
METRICS = ("context_all_evidence", "context_span_recall", "candidate_span_recall_at_20",
           "reachable_parent_all_evidence", "route_union_parent_all_evidence",
           "gold_character_precision", "context_chars", "context_redundancy")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exclusive_json(path: Path, value) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def strict_alignment(audit: dict, transcript: str) -> None:
    if (audit.get("alignment_method") != "exact-source-render"
            or audit.get("exact_source_coordinate_verification") is not True
            or audit.get("confidence") != "exact"
            or audit.get("aligned_transcript_chars") != len(transcript)
            or any(audit.get(key) != 0 for key in (
                "unaligned_transcript_chars", "unaligned_transcript_lines",
                "ambiguous_transcript_lines", "ambiguous_topic_words",
                "unaligned_rendered_source_words")) or audit.get("errors") != []):
        raise EvaluationProtocolError("Source-assisted input requires exact complete transcript alignment.")


def compact_audit(audit: dict) -> dict:
    return {**{key: value for key, value in audit.items() if key != "word_alignments"},
            "word_alignments_sha256": digest(audit["word_alignments"]),
            "word_alignment_count": len(audit["word_alignments"])}


def local_settings(settings: Settings) -> Settings:
    for endpoint in (settings.ollama_url, settings.qdrant_url):
        parsed = urlparse(endpoint)
        try:
            local = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            local = False
        if not local or parsed.scheme != "http":
            raise EvaluationProtocolError("This runner permits local HTTP Ollama and Qdrant only.")
    if settings.embedding_model != "bge-m3" or settings.embedding_dimension != 1024:
        raise EvaluationProtocolError("This frozen comparison requires the original BGE-M3 model.")
    return settings.model_copy(update=FIXED_SETTINGS)


def verify_embedding_identity(actual: dict, expected: dict) -> None:
    # info() can gain diagnostic fields without changing the effective model.
    # These stable identity fields must all exist and match the original run.
    fields = ("provider", "model", "digest", "dimension", "fingerprint")
    if any(field not in actual or field not in expected or actual[field] != expected[field]
           for field in fields):
        raise EvaluationProtocolError("Original BGE-M3 embedding identity was not reproduced.")


def source_subset(data: dict) -> tuple[dict, list]:
    meetings = {m["meeting_id"]: m for m in data["meetings"] if m.get("source_corpus") == "ami"}
    if not meetings or any(m["visibility"] != "public" or m.get("segments") for m in meetings.values()):
        raise EvaluationProtocolError("Require public AMI transcripts with no preexisting segments.")
    cases = [case for case in data["cases"] if case["meeting_id"] in meetings]
    return meetings, cases


def load_dev_config(selection_path: Path) -> tuple[RefinedSemanticChunkingConfig, dict]:
    """Authenticate a completed DEV decision without opening any boundary TEST."""
    selection = json.loads(selection_path.read_text())
    arms = default_arms("refined")
    grid = _serialize_arms(arms)
    dev_path = Path(selection["dev_report_path"])
    if (selection["configuration_family"] != "refined"
            or selection["config_grid_sha256"] != digest(grid)
            or file_hash(dev_path) != selection["dev_report_sha256"]):
        raise EvaluationProtocolError("Frozen refined DEV configuration or report changed.")
    dev = json.loads(dev_path.read_text())
    if (dev["split"] != "dev" or not dev["meetings"]
            or set(dev["active_arms"]) != set(arms)
            or any(set(row["arms"]) != set(arms) for row in dev["meetings"])
            or select_dev_winner(dev["summary"], arms) != selection["winner"]
            or grid[selection["winner"]] != selection["winner_config"]):
        raise EvaluationProtocolError("Profile must come from the complete independent boundary DEV grid.")
    for name in ("refined_semantic_chunking.py", "semantic_chunking.py", "chunking.py", "ami_topics.py"):
        source = Path(__file__).resolve().parents[1] / "src/meeting_agent" / name
        if file_hash(source) != selection["source_code_sha256"][name]:
            raise EvaluationProtocolError("Calibrated chunking implementation changed.")
    config = RefinedSemanticChunkingConfig(**selection["winner_config"]["config"])
    audit = {key: selection[key] for key in (
        "winner", "winner_config", "dev_report_path", "dev_report_sha256", "config_grid_sha256",
        "selection_rule", "source_code_sha256", "embedding_identity", "configuration_family")}
    audit["selection_snapshot_at"] = datetime.now(UTC).isoformat()
    audit["test_read"] = False
    return config, audit


def prepare(dataset: Path, raw_root: Path, baseline: Path, output: Path, data_dir: Path,
            selection_path: Path) -> Path:
    """Freeze source-only annotations and executable code, with no retrieval calls."""
    output = output.resolve()
    preregistration = output.with_suffix(".preregistration.json")
    source_root = output.parent / "source"
    if output.exists() or preregistration.exists() or source_root.exists():
        raise EvaluationProtocolError("Refusing to overwrite an existing report, registration, or code snapshot.")
    frozen_at = datetime.now(UTC).isoformat()
    refined_config, dev_selection = load_dev_config(selection_path)
    protocol = {"arms": list(ARMS), "chunking_config": asdict(refined_config),
                "refined_config": asdict(refined_config),
                "budget_rule": BUDGET_RULE, "passage_config": asdict(budget_config(refined_config, 6000, 6)),
                "fixed_settings": FIXED_SETTINGS, "candidate_limit": 20, "top_k": 6,
                "max_context_chars": 6000, "rrf_constant": 60, "topic_level": 0,
                "query_policy": "original_question_only", "planned_queries": [],
                "changed_variable": "Primary matched-coarse versus budget-passages: parent return granularity only, exact same fine children and ranking. Original versus matched-coarse: child partition only, exact same coarse parents.",
                "interpretation": "One return-budget-derived size rule, declared before queries; known regression, no QA-selected sizes or claims of blind generalization.",
                "selection": "All AMI cases in the existing dataset, including abstain cases; no QA-dependent tuning.",
                "bootstrap": "1000 deterministic group_id block-resampling draws; descriptive only."}
    data, dataset_sha = _load_dataset(dataset)
    meetings, cases = source_subset(data)
    previous = json.loads(baseline.read_text())
    if (previous["status"] != "completed" or previous["dataset"]["sha256"] != dataset_sha
            or previous["protocol"]["fixed_settings"]["retrieval_mode"] != "hybrid"
            or previous["protocol"]["chunking_config"]["semantic_backend"] != "embedding"):
        raise EvaluationProtocolError("Historical baseline must be completed hybrid embedding on the same dataset.")
    source_rows = {}
    for identifier, meeting in meetings.items():
        source_id = meeting["source_record_id"].removeprefix("ami-")
        segments, audit = align_ami_topics(raw_root, source_id, meeting["transcript"], topic_level=0)
        strict_alignment(audit, meeting["transcript"])
        source_rows[identifier] = {"segments": [segment.model_dump() for segment in segments],
                                   "audit": compact_audit(audit)}
    output.parent.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[1]
    files = list((project / "src/meeting_agent").glob("*.py")) + [Path(__file__).resolve()]
    hashes = {}
    for source in files:
        relative = source.relative_to(project)
        target = source_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        hashes[str(relative)] = file_hash(target)
    annotations = output.with_suffix(".source-inputs.json")
    exclusive_json(annotations, source_rows)
    registration = {"protocol_version": PROTOCOL, "parameters_frozen_at": frozen_at,
                    "protocol": protocol, "source_root": str(source_root), "source_sha256": hashes,
                    "dataset_path": str(dataset.resolve()), "dataset_sha256": dataset_sha,
                    "baseline_path": str(baseline.resolve()), "baseline_sha256": file_hash(baseline),
                    "raw_root": str(raw_root.resolve()), "annotations_path": str(annotations),
                    "annotations_sha256": file_hash(annotations), "output": str(output),
                    "data_dir": str(data_dir.resolve()), "selected_meeting_ids": list(meetings),
                    "dev_selection": dev_selection,
                    "selected_case_ids": [case["case_id"] for case in cases],
                    "answer_count": sum(c["expected"]["type"] == "answer" for c in cases),
                    "abstain_count": sum(c["expected"]["type"] == "abstain" for c in cases),
                    "expected_embedding": previous["embedding"]}
    exclusive_json(preregistration, registration)
    return preregistration


def verify_registration(registration: dict, *, require_snapshot: bool = True) -> None:
    if registration["protocol_version"] != PROTOCOL or registration["protocol"]["budget_rule"] != BUDGET_RULE:
        raise EvaluationProtocolError("Registration protocol or configuration changed.")
    if registration["protocol"]["refined_config"] != registration["dev_selection"]["winner_config"]["config"]:
        raise EvaluationProtocolError("Refined configuration differs from the frozen DEV winner.")
    derived = budget_config(RefinedSemanticChunkingConfig(**registration["protocol"]["refined_config"]), 6000, 6)
    if asdict(derived) != registration["protocol"]["passage_config"]:
        raise EvaluationProtocolError("Passage sizes differ from the frozen return-budget rule.")
    root = Path(registration["source_root"])
    if require_snapshot and Path(__file__).resolve() != root / "scripts/evaluate_source_budgeted.py":
        raise EvaluationProtocolError("Execute the preregistered script from its source snapshot.")
    for relative, expected in registration["source_sha256"].items():
        if file_hash(root / relative) != expected:
            raise EvaluationProtocolError("Executable source snapshot changed.")
    for key in ("dataset", "baseline", "annotations"):
        if file_hash(Path(registration[f"{key}_path"])) != registration[f"{key}_sha256"]:
            raise EvaluationProtocolError("A frozen input changed.")
    selection = registration["dev_selection"]
    if file_hash(Path(selection["dev_report_path"])) != selection["dev_report_sha256"]:
        raise EvaluationProtocolError("Frozen boundary DEV report changed.")
    annotations = json.loads(Path(registration["annotations_path"]).read_text())
    for row in annotations.values():
        for relative, expected in row["audit"]["source_files_sha256"].items():
            if file_hash(Path(registration["raw_root"]) / relative) != expected:
                raise EvaluationProtocolError("AMI source annotation changed after registration.")


def reachability(case, hierarchy, candidates, diagnostics, evidence) -> dict:
    union = set(identifier for route in diagnostics["query_routes"]
                for key in ("bm25_ids", "dense_ids") for identifier in route[key])
    def expand(children):
        return [parent for parent in hierarchy.parents if any(
            parent.char_start < c.char_end and parent.char_end > c.char_start for c in children)]
    selected = _score(case, candidates, expand(candidates))
    routes = _score(case, candidates, expand([c for c in hierarchy.children if c.chunk_id in union]))
    final = _score(case, candidates, evidence)
    failure = None
    if case["expected"]["type"] == "answer" and not final["context_all_evidence"]:
        failure = ("parent_packing" if selected["context_all_evidence"] else "fusion_truncation"
                   if routes["context_all_evidence"] else "route_recall")
    return {"reachable_parent_all_evidence": selected["context_all_evidence"],
            "route_union_parent_all_evidence": routes["context_all_evidence"],
            "failure_layer": failure, "context_budget_occupancy": final["context_chars"] / 6000}


def verify_baseline_build(item: dict, previous: dict) -> None:
    for field in ("children_sha256", "parent_intervals_sha256", "child_count", "parent_count"):
        if item[field] != previous[field]:
            raise EvaluationProtocolError(f"Unmarked v2 build differs from historical baseline: {field}.")


def verify_baseline_case(item: dict, previous: dict) -> None:
    for field in ("candidate_ranking_sha256", "evidence", "gold_spans", "context_all_evidence",
                  "context_span_recall", "candidate_span_recall_at_20", "context_chars"):
        if item[field] != previous[field]:
            raise EvaluationProtocolError(f"Unmarked v2 retrieval differs from historical baseline: {field}.")


def aggregate(report: dict) -> None:
    rows = report["cases"]
    report["strategies"] = {arm: {"summary": _summary(rows, arm),
        "by_group": {group: _summary([r for r in rows if r["group_id"] == group], arm)
                     for group in sorted({r["group_id"] for r in rows})},
        "failure_layers": {layer: sum(r["arms"][arm]["failure_layer"] == layer for r in rows)
                           for layer in ("parent_packing", "fusion_truncation", "route_recall")},
        "source_size_cost": {"total_children": sum(b["child_count"] for b in report["builds"] if b["arm"] == arm),
                             "total_parents": sum(b["parent_count"] for b in report["builds"] if b["arm"] == arm),
                             "total_indexed_text_chars": sum(b["indexed_text_chars"] for b in report["builds"] if b["arm"] == arm)},
        "negative_mean_context_chars": mean(r["arms"][arm]["context_chars"] for r in rows if not r["answerable"])
        if any(not r["answerable"] for r in rows) else None} for arm in ARMS}
    report["paired_comparisons"] = {}
    for name, before, after in (("child_partition", ARMS[0], ARMS[1]),
                                 ("return_granularity", ARMS[1], ARMS[2]),
                                 ("end_to_end", ARMS[0], ARMS[2])):
        deltas = [{"case_id": r["case_id"], "group_id": r["group_id"], **{
            metric: r["arms"][after][metric] - r["arms"][before][metric]
            if r["arms"][after].get(metric) is not None and r["arms"][before].get(metric) is not None else None
            for metric in METRICS}} for r in rows]
        report["paired_comparisons"][name] = {"before": before, "after": after, "case_deltas": deltas,
            "wins": [d["case_id"] for d in deltas if d["context_all_evidence"] == 1],
            "losses": [d["case_id"] for d in deltas if d["context_all_evidence"] == -1],
            "metrics": {metric: _delta_stats([d[metric] for d in deltas if d[metric] is not None],
                                              [d["group_id"] for d in deltas if d[metric] is not None])
                        for metric in METRICS}}
    report["paired_comparison"] = report["paired_comparisons"]["return_granularity"]


def execute(preregistration: Path, *, retriever=None, require_snapshot=True) -> dict:
    registration = json.loads(preregistration.read_text())
    verify_registration(registration, require_snapshot=require_snapshot)
    output = Path(registration["output"])
    if output.exists():
        raise EvaluationProtocolError("Refusing to overwrite an existing execution report.")
    settings = local_settings(Settings().model_copy(update={"data_dir": Path(registration["data_dir"])}))
    owned = retriever is None
    if owned:
        retriever = RetrievalService(settings)
    if any(getattr(retriever.settings, key) != value for key, value in FIXED_SETTINGS.items()):
        raise EvaluationProtocolError("Injected retriever changed a frozen downstream setting.")
    data, _ = _load_dataset(Path(registration["dataset_path"]))
    meetings, cases = source_subset(data)
    if list(meetings) != registration["selected_meeting_ids"] or [c["case_id"] for c in cases] != registration["selected_case_ids"]:
        raise EvaluationProtocolError("Selected source inventory changed.")
    annotations = json.loads(Path(registration["annotations_path"]).read_text())
    previous = json.loads(Path(registration["baseline_path"]).read_text())
    previous_builds = {b["source_meeting_id"]: b for b in previous["builds"] if b["arm"] == "source_refined_v31"}
    previous_cases = {c["case_id"]: c["arms"]["source_refined_v31"] for c in previous["cases"]}
    workspace = "source-budgeted-regression-" + file_hash(preregistration)[:20]
    refined_config = RefinedSemanticChunkingConfig(**registration["protocol"]["refined_config"])
    report = {"protocol_version": PROTOCOL, "protocol": registration["protocol"],
              "status": "running", "started_at": datetime.now(UTC).isoformat(), "workspace_id": workspace,
              "preregistration_sha256": file_hash(preregistration), "registration": registration,
              "dataset": {"dataset_id": data.get("dataset_id"), "sha256": registration["dataset_sha256"],
                          "selected_meeting_count": len(meetings), "selected_case_count": len(cases),
                          "reused_regression_not_blind": True},
              "source_audits": {key: row["audit"] for key, row in annotations.items()},
              "limitations": ["Source-assisted input is not an automatic topic detector improvement.",
                              "All arms receive identical source metadata. Matched coarse and budget passages use exactly the same children and rankings; only parent return granularity changes.",
                              "The sole passage size rule derives from 6000/6 context slots with a fixed 50% semantic allowance; no QA outcome selects a size.",
                              "The v3.1 profile is fixed by independent boundary DEV; no boundary TEST file is required or read by this source-assisted comparison.",
                              "Known public QA regression: no blind generalization or parameter selection claim.",
                              "Evidence coverage is strict source-interval coverage, not answer accuracy.",
                              "Abstain context occupancy is not generated-answer refusal accuracy.",
                              "All query and embedding traffic stays on local Ollama/Qdrant; no answer model calls."],
              "builds": [], "cases": []}
    _save(report, output)
    try:
        report["embedding"] = retriever.embedder.info()
        verify_embedding_identity(report["embedding"], registration["expected_embedding"])
        hierarchies = {}
        for identifier, meeting in meetings.items():
            all_start = time.perf_counter()
            segments = [TranscriptSegment.model_validate(s) for s in annotations[identifier]["segments"]]
            coarse = build_source_refined_hierarchy(identifier, meeting["transcript"], config=refined_config,
                segments=segments, embedder=retriever.embedder)
            fine = build_budgeted_source_hierarchy(identifier, meeting["transcript"], config=refined_config,
                segments=segments, embedder=retriever.embedder, context_budget=6000, top_k=6, coarse_hierarchy=coarse)
            matched = matched_coarse_parent_view(fine, coarse)
            if _children_hash(fine.children) != _children_hash(matched.children) or matched.parents != coarse.parents:
                raise EvaluationProtocolError("Matched controls changed the indexed children or coarse parent inventory.")
            built = dict(zip(ARMS, (coarse, matched, fine), strict=True))
            all_chunking_ms = round((time.perf_counter() - all_start) * 1000, 3)
            for arm in ARMS:
                hierarchy = built[arm]
                item = {"source_meeting_id": identifier, "arm": arm, "status": "ready",
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "children_sha256": _children_hash(hierarchy.children),
                        "parent_intervals_sha256": digest([(p.char_start, p.char_end) for p in hierarchy.parents]),
                        "source_sha256": meeting["transcript_sha256"], "source_segment_count": len(segments),
                        "indexed_text_chars": sum(len(c.text) for c in hierarchy.children),
                        "all_arms_chunking_ms": all_chunking_ms,
                        "chunking": hierarchy.diagnostics}
                if arm == ARMS[0]:
                    verify_baseline_build(item, previous_builds[identifier])
                    item["historical_build_exact_match"] = True
                index_start = time.perf_counter()
                index = retriever.index.build(workspace, identifier, hierarchy.children)
                if index.get("status") != "ready":
                    raise EvaluationProtocolError("Complete source inventory index is not ready.")
                item["index"] = {key: index[key] for key in ("status", "index_version", "chunk_count", "reused", "embedding_fingerprint") if key in index}
                item["index_build_ms"] = round((time.perf_counter() - index_start) * 1000, 3)
                report["builds"].append(item)
                hierarchies[identifier, arm] = hierarchy
                _save(report, output)
            print(f"Source topics: indexed {identifier}.", flush=True)
        for position, case in enumerate(cases):
            identifier = case["meeting_id"]
            row = {"case_id": case["case_id"], "source_meeting_id": identifier,
                   "benchmark_split": case["benchmark_split"], "group_id": meetings[identifier]["group_id"],
                   "language": meetings[identifier]["language"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer", "question_sha256": hashlib.sha256(case["question"].encode()).hexdigest(),
                   "filters_sha256": digest(case.get("retrieval_filters")), "arms": {}}
            order = ARMS[position % len(ARMS):] + ARMS[:position % len(ARMS)]
            row["arm_execution_order"] = list(order)
            ranks_by_children = {}
            for arm in order:
                hierarchy = hierarchies[identifier, arm]
                start = time.perf_counter()
                filters = RetrievalFilters.model_validate(case["retrieval_filters"]) if case.get("retrieval_filters") else None
                evidence, diagnostics = retriever.retrieve_hierarchy(workspace, identifier, hierarchy,
                    case["question"], [], mode="hybrid", top_k=6, max_chars=6000, filters=filters)
                if diagnostics.get("temporal_intent") is not False:
                    raise EvaluationProtocolError("Temporal expansion must stay disabled.")
                candidates = _validate_hierarchy_result(hierarchy, evidence, diagnostics, "hybrid", identifier,
                    meetings[identifier]["transcript"], 6000, case["question"])
                item = {"status": "ok", **_score(case, candidates, evidence), **_context_efficiency(case, evidence),
                        **reachability(case, hierarchy, candidates, diagnostics, evidence),
                        "candidate_ranking_sha256": digest(diagnostics["candidate_ranks"]),
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "observed_retrieval_ms": round((time.perf_counter() - start) * 1000, 3),
                        "diagnostics": _safe_diagnostics(diagnostics),
                        "returned_source_contexts": [c.model_dump() for c in evidence],
                        "candidate_source_contexts": [c.model_dump() for c in candidates]}
                if arm == ARMS[0]:
                    verify_baseline_case(item, previous_cases[case["case_id"]])
                    item["historical_retrieval_exact_match"] = True
                children_hash = _children_hash(hierarchy.children)
                if children_hash in ranks_by_children and ranks_by_children[children_hash] != item["candidate_ranking_sha256"]:
                    raise EvaluationProtocolError("Identical matched children produced different retrieval rankings.")
                ranks_by_children[children_hash] = item["candidate_ranking_sha256"]
                row["arms"][arm] = item
            report["cases"].append(row)
            _save(report, output)
            print(f"Source topics: case {position + 1}/{len(cases)} complete.", flush=True)
        verify_registration(registration, require_snapshot=require_snapshot)
        aggregate(report)
        report.update(status="completed", completed_at=datetime.now(UTC).isoformat(), embedding_stats=_stats(retriever.embedder))
        _save(report, output)
        return report
    except BaseException as error:
        report.update(status="failed", error_class=type(error).__name__,
                      protocol_error=str(error) if isinstance(error, EvaluationProtocolError) else None)
        _save(report, output)
        raise
    finally:
        if owned:
            retriever.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--dataset", type=Path, required=True)
    prep.add_argument("--raw-root", type=Path, required=True)
    prep.add_argument("--baseline", type=Path, required=True)
    prep.add_argument("--output", type=Path, required=True)
    prep.add_argument("--data-dir", type=Path, default=Path("runtime/chunking-evaluation"))
    prep.add_argument("--selection", type=Path, required=True)
    run = commands.add_parser("execute")
    run.add_argument("--preregistration", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        path = prepare(args.dataset, args.raw_root, args.baseline, args.output, args.data_dir, args.selection)
        print(json.dumps({"preregistration": str(path), "snapshot_script": str(path.parent / "source/scripts/evaluate_source_budgeted.py")}))
    else:
        report = execute(args.preregistration)
        print(json.dumps({"status": report["status"], "strategies": report["strategies"],
                          "paired_comparison": report["paired_comparison"]}))


if __name__ == "__main__":
    main()
