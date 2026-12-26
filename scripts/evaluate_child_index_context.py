"""Child index-context ablation with frozen v2 source geometry and parent returns.

Prepare snapshots every executable source file before the first query. Execute
only that snapshot: compare plain v2 children with source-only dependency
context, using the same parents, original hybrid retriever and context budget.
This is an already inspected QA regression; no boundary TEST data is read.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import shutil
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from urllib.parse import urlparse

from meeting_agent.chunk_context import CONTEXT_POLICY, enrich_child_context
from meeting_agent.chunking import ChunkingConfig, build_hierarchy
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
from meeting_agent.hybrid_evaluation import EvaluationProtocolError, _load_dataset, _score, _stats
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.schemas import MeetingInput, RetrievalFilters

PROTOCOL = "frozen-v2-child-index-context-only-v1"
ARMS = ("v2_plain", "v2_child_context")
BASELINE_ARM = "semantic_topic"
CONFIG = ChunkingConfig(child_strategy="semantic", parent_strategy="topic",
                        semantic_backend="embedding", similarity_threshold=.55,
                        min_semantic_chars=80, max_child_chars=900,
                        max_parent_chars=6000, overlap_turns=0, protect_dialogue_pairs=False)
CONTEXT_FIELDS = {"search_text", "search_context_spans", "search_context_reason"}
CONTEXT_MAX_CHARS = 400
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


def frozen_protocol() -> dict:
    return {
        "arms": list(ARMS), "baseline_arm": BASELINE_ARM,
        "chunking_config": asdict(CONFIG), "child_context_policy": CONTEXT_POLICY,
        "child_context_max_chars": CONTEXT_MAX_CHARS, "fixed_settings": FIXED_SETTINGS,
        "candidate_limit": 20, "top_k": 6, "max_context_chars": 6000, "rrf_constant": 60,
        "query_policy": "original_question_only", "planned_queries": [],
        "changed_variable": "Only child search representation: original text versus exact source dependency context, on identical v2 children and parents.",
        "representation_routes": ["bm25", "dense"],
        "geometry_control": "Exact ordered child source fields and parent objects; child IDs, source text, offsets, metadata and parent mapping unchanged.",
        "historical_control": "Original workspace and v2 index identity; assert exact baseline build, candidate rankings, gold coverage and returned evidence.",
        "selection": "Entire known 12-meeting/36-case QA inventory, including negatives; no selection by outcome.",
        "parameter_tuning": "None; fixed 400-character context and existing dependency regex snapshot before retrieval.",
        "no_boundary_test_input": True,
        "bootstrap": "1000 deterministic group_id block-resampling draws; descriptive only.",
    }


def assert_source_geometry(plain, contextual) -> dict:
    before = [c.model_dump(exclude=CONTEXT_FIELDS) for c in plain.children]
    after = [c.model_dump(exclude=CONTEXT_FIELDS) for c in contextual.children]
    parents = [p.model_dump() for p in plain.parents]
    if (before != after or parents != [p.model_dump() for p in contextual.parents]
            or plain.transcript != contextual.transcript or plain.config != contextual.config):
        raise EvaluationProtocolError("Child index context changed source geometry, metadata or parent return objects.")
    return {"identical_source_geometry": True, "child_source_fields_sha256": digest(before),
            "parent_objects_sha256": digest(parents)}


def prepare(dataset: Path, baseline: Path, output: Path, data_dir: Path) -> Path:
    output = output.resolve()
    preregistration = output.with_suffix(".preregistration.json")
    source_root = output.parent / "source"
    if output.exists() or preregistration.exists() or source_root.exists():
        raise EvaluationProtocolError("Refusing to overwrite an existing report, registration, or code snapshot.")
    frozen_at = datetime.now(UTC).isoformat()
    protocol = frozen_protocol()
    data, dataset_sha = _load_dataset(dataset)
    previous = json.loads(baseline.read_text())
    if (previous["status"] != "completed" or previous["dataset"]["sha256"] != dataset_sha
            or previous["protocol"]["mode"] != "hybrid"
            or previous["protocol"]["semantic_backend"] != "embedding"
            or ChunkingConfig(**previous["protocol"]["arms"][BASELINE_ARM]) != CONFIG
            or previous["protocol"]["candidate_limit"] != 20
            or previous["protocol"]["top_k"] != 6 or previous["protocol"]["max_context_chars"] != 6000
            or len(data["meetings"]) != 12 or len(data["cases"]) != 36
            or {c["case_id"] for c in previous["cases"]} != {c["case_id"] for c in data["cases"]}
            or any(c["arms"][BASELINE_ARM]["status"] != "ok" for c in previous["cases"])):
        raise EvaluationProtocolError("Require completed original v2 hybrid baseline on the entire known 12-meeting/36-case dataset.")
    if previous["workspace_id"] != "chunk-eval-" + dataset_sha[:16]:
        raise EvaluationProtocolError("Baseline workspace differs from the original deterministic dataset scope.")
    output.parent.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[1]
    files = sorted((project / "src/meeting_agent").rglob("*.py")) + [Path(__file__).resolve()]
    hashes = {}
    for source in files:
        relative = source.relative_to(project)
        target = source_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        hashes[str(relative)] = file_hash(target)
    registration = {
        "protocol_version": PROTOCOL, "parameters_frozen_at": frozen_at,
        "protocol": protocol, "source_root": str(source_root), "source_sha256": hashes,
        "dataset_path": str(dataset.resolve()), "dataset_sha256": dataset_sha,
        "baseline_path": str(baseline.resolve()), "baseline_sha256": file_hash(baseline),
        "output": str(output), "data_dir": str(data_dir.resolve()),
        "workspace_id": previous["workspace_id"],
        "selected_meeting_ids": [m["meeting_id"] for m in data["meetings"]],
        "selected_case_ids": [c["case_id"] for c in data["cases"]],
        "answer_count": sum(c["expected"]["type"] == "answer" for c in data["cases"]),
        "abstain_count": sum(c["expected"]["type"] == "abstain" for c in data["cases"]),
        "expected_embedding": previous["embedding"],
    }
    exclusive_json(preregistration, registration)
    return preregistration


def verify_registration(registration: dict, *, require_snapshot: bool = True) -> None:
    if registration["protocol_version"] != PROTOCOL or registration["protocol"] != frozen_protocol():
        raise EvaluationProtocolError("Registration protocol or fixed configuration changed.")
    root = Path(registration["source_root"])
    if require_snapshot:
        if Path(__file__).resolve() != root / "scripts/evaluate_child_index_context.py":
            raise EvaluationProtocolError("Execute the preregistered script from its source snapshot.")
        package = sys.modules["meeting_agent"]
        if any(Path(path).resolve() != root / "src/meeting_agent" for path in package.__path__):
            raise EvaluationProtocolError("Lazy runtime imports must resolve inside the frozen package.")
        for name, module in list(sys.modules.items()):
            if name.startswith("meeting_agent.") and getattr(module, "__file__", None):
                if not Path(module.__file__).resolve().is_relative_to(root / "src/meeting_agent"):
                    raise EvaluationProtocolError("All runtime imports must come from the frozen source snapshot.")
    for relative, expected in registration["source_sha256"].items():
        if file_hash(root / relative) != expected:
            raise EvaluationProtocolError("Executable source snapshot changed.")
    for key in ("dataset", "baseline"):
        if file_hash(Path(registration[f"{key}_path"])) != registration[f"{key}_sha256"]:
            raise EvaluationProtocolError("A frozen input changed.")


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
    deltas = [{"case_id": r["case_id"], "group_id": r["group_id"], **{
        metric: r["arms"][ARMS[1]][metric] - r["arms"][ARMS[0]][metric]
        if r["arms"][ARMS[1]].get(metric) is not None and r["arms"][ARMS[0]].get(metric) is not None else None
        for metric in METRICS}} for r in rows]
    report["paired_comparison"] = {"before": ARMS[0], "after": ARMS[1], "case_deltas": deltas,
        "wins": [d["case_id"] for d in deltas if d["context_all_evidence"] == 1],
        "losses": [d["case_id"] for d in deltas if d["context_all_evidence"] == -1],
        "metrics": {metric: _delta_stats([d[metric] for d in deltas if d[metric] is not None],
                                          [d["group_id"] for d in deltas if d[metric] is not None])
                    for metric in METRICS}}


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
    meetings = {m["meeting_id"]: m for m in data["meetings"]}
    cases = data["cases"]
    if list(meetings) != registration["selected_meeting_ids"] or [c["case_id"] for c in cases] != registration["selected_case_ids"]:
        raise EvaluationProtocolError("Selected source inventory changed.")
    sources = {identifier: MeetingInput(title=m["title"], transcript=m["transcript"],
                meeting_date=m.get("meeting_date"), segments=m.get("segments", []))
               for identifier, m in meetings.items()}
    previous = json.loads(Path(registration["baseline_path"]).read_text())
    previous_builds = {b["source_meeting_id"]: b for b in previous["builds"] if b["arm"] == BASELINE_ARM}
    previous_cases = {c["case_id"]: c["arms"][BASELINE_ARM] for c in previous["cases"]}
    workspace = registration["workspace_id"]
    report = {"protocol_version": PROTOCOL, "protocol": registration["protocol"],
              "status": "running", "started_at": datetime.now(UTC).isoformat(), "workspace_id": workspace,
              "preregistration_sha256": file_hash(preregistration), "registration": registration,
              "dataset": {"dataset_id": data.get("dataset_id"), "sha256": registration["dataset_sha256"],
                          "selected_meeting_count": len(meetings), "selected_case_count": len(cases),
                          "reused_regression_not_blind": True},
              "limitations": [
                  "Known QA regression only: no blind generalization or default-promotion claim.",
                  "Only index representation changes; evidence scoring uses original source text and offsets.",
                  "Dependency context is a fixed source-only heuristic; it does not resolve every reference.",
                  "BM25 and dense both use the enriched representation; their combination is the treatment.",
                  "Evidence coverage is strict source-interval coverage, not generated-answer accuracy.",
                  "Abstain context occupancy is not refusal accuracy.",
                  "Local Ollama/Qdrant only; no answer model calls or boundary TEST inputs.",
              ], "builds": [], "geometry_controls": [], "cases": []}
    _save(report, output)
    try:
        report["embedding"] = retriever.embedder.info()
        verify_embedding_identity(report["embedding"], registration["expected_embedding"])
        hierarchies = {}
        for identifier, source in sources.items():
            start = time.perf_counter()
            plain = build_hierarchy(identifier, source.transcript, config=CONFIG,
                                    segments=source.segments, embedder=retriever.embedder)
            geometry_build_ms = (time.perf_counter() - start) * 1000
            start = time.perf_counter()
            contextual, context_audit = enrich_child_context(plain, max_context_chars=CONTEXT_MAX_CHARS)
            context_enrichment_ms = (time.perf_counter() - start) * 1000
            controls = assert_source_geometry(plain, contextual)
            report["geometry_controls"].append({"source_meeting_id": identifier, **controls,
                                                 "context": context_audit})
            for arm, hierarchy in zip(ARMS, (plain, contextual), strict=True):
                item = {"source_meeting_id": identifier, "arm": arm, "status": "ready",
                        "child_count": len(hierarchy.children), "parent_count": len(hierarchy.parents),
                        "children_sha256": _children_hash(hierarchy.children),
                        "parent_intervals_sha256": digest([(p.char_start, p.char_end) for p in hierarchy.parents]),
                        **controls, "source_sha256": meetings[identifier]["transcript_sha256"],
                        "indexed_text_chars": sum(len(c.search_text if c.search_text is not None else c.text)
                                                  for c in hierarchy.children),
                        "source_text_chars": sum(len(c.text) for c in hierarchy.children),
                        "contextualized_children": sum(c.search_text is not None for c in hierarchy.children),
                        "geometry_build_ms": round(geometry_build_ms, 3),
                        "context_enrichment_ms": round(context_enrichment_ms, 3) if arm == ARMS[1] else 0.0,
                        "chunking_ms": round(geometry_build_ms + (context_enrichment_ms if arm == ARMS[1] else 0), 3),
                        "chunking": hierarchy.diagnostics}
                if arm == ARMS[0]:
                    verify_baseline_build(item, previous_builds[identifier])
                    item["historical_build_exact_match"] = True
                index_start = time.perf_counter()
                index = retriever.index.build(workspace, identifier, hierarchy.children)
                if index.get("status") != "ready":
                    raise EvaluationProtocolError("Complete source inventory index is not ready.")
                if arm == ARMS[0] and index["index_version"] != previous_builds[identifier]["index"]["index_version"]:
                    raise EvaluationProtocolError("Plain child index identity differs from the historical baseline.")
                item["index"] = {key: index[key] for key in ("status", "index_version", "chunk_count", "reused", "embedding_fingerprint") if key in index}
                item["index_build_ms"] = round((time.perf_counter() - index_start) * 1000, 3)
                report["builds"].append(item)
                hierarchies[identifier, arm] = hierarchy
                _save(report, output)
            print(f"Child context: indexed {identifier}.", flush=True)
        for position, case in enumerate(cases):
            identifier = case["meeting_id"]
            row = {"case_id": case["case_id"], "source_meeting_id": identifier,
                   "benchmark_split": case["benchmark_split"], "group_id": meetings[identifier]["group_id"],
                   "language": meetings[identifier]["language"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer", "question_sha256": hashlib.sha256(case["question"].encode()).hexdigest(),
                   "filters_sha256": digest(case.get("retrieval_filters")), "arms": {}}
            start = time.perf_counter()
            retriever.embedder.embed([case["question"]])
            row["query_embedding"] = {"status": "ok", "observed_ms": round((time.perf_counter() - start) * 1000, 3)}
            order = ARMS[position % 2:] + ARMS[:position % 2]
            row["arm_execution_order"] = list(order)
            for arm in order:
                hierarchy = hierarchies[identifier, arm]
                start = time.perf_counter()
                filters = RetrievalFilters.model_validate(case["retrieval_filters"]) if case.get("retrieval_filters") else None
                evidence, diagnostics = retriever.retrieve_hierarchy(workspace, identifier, hierarchy,
                    case["question"], [], mode="hybrid", top_k=6, max_chars=6000, filters=filters)
                if (diagnostics.get("temporal_intent") is not False or diagnostics.get("fallback") is not False
                        or len(diagnostics["query_routes"]) != 1
                        or diagnostics["query_routes"][0]["query"] != case["question"]):
                    raise EvaluationProtocolError("Retrieval enabled an unfrozen expansion or query plan.")
                candidates = _validate_hierarchy_result(hierarchy, evidence, diagnostics, "hybrid", identifier,
                    sources[identifier].transcript, 6000, case["question"])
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
                row["arms"][arm] = item
            report["cases"].append(row)
            _save(report, output)
            print(f"Child context: case {position + 1}/{len(cases)} complete.", flush=True)
        verify_registration(registration, require_snapshot=require_snapshot)
        verify_embedding_identity(retriever.embedder.info(), registration["expected_embedding"])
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
    prep.add_argument("--baseline", type=Path, required=True)
    prep.add_argument("--output", type=Path, required=True)
    prep.add_argument("--data-dir", type=Path, default=Path("runtime/chunking-evaluation"))
    run = commands.add_parser("execute")
    run.add_argument("--preregistration", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        path = prepare(args.dataset, args.baseline, args.output, args.data_dir)
        print(json.dumps({"preregistration": str(path), "snapshot_script": str(path.parent / "source/scripts/evaluate_child_index_context.py")}))
    else:
        report = execute(args.preregistration)
        print(json.dumps({"status": report["status"], "strategies": report["strategies"],
                          "paired_comparison": report["paired_comparison"]}))


if __name__ == "__main__":
    main()
