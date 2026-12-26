"""Auditable staged experiments on a known retrieval regression dataset.

Stage 1 replays saved candidate rankings, changing only evidence assembly. Gold
labels are passed to scoring after every arm has returned source intervals.
Historical dev/test labels are explicitly treated as known regression cases.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import struct
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from meeting_agent.chunking import (
    ChunkHierarchy,
    ChunkingConfig,
    _aggregate,
    _clip_segments,
    _line_number,
    build_hierarchy,
)
from meeting_agent.chunking_evaluation import (
    _arm_configs,
    _canonical_hash,
    _children_hash,
    _context_efficiency,
    _delta_stats,
)
from meeting_agent.hybrid_evaluation import (
    CANDIDATE_LIMIT,
    TOP_K,
    EvaluationProtocolError,
    _load_dataset,
    _score,
    _sha256,
    _summarize,
)
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.schemas import Chunk, MeetingInput, RetrievalFilters

PROTOCOL_VERSION = "retrieval-iteration-v1"
HIERARCHY_ARMS = ("semantic_topic", "semantic_topic_overlap")
PACKING_VARIANTS = ("coalesced", "coverage", "coverage_temporal")
MAX_CHARS = 6000
HYPOTHESES = {
    "coalesced": "Merging contiguous duplicate parent fragments before counting windows recovers evidence lost to the six-window limit.",
    "coverage": "Selecting context using all candidate hits and question aspects recovers omitted evidence within the same 6000-character budget.",
    "coverage_temporal": "Adding a question-triggered latest-relevant-state reservation recovers final decisions without taking the last unrelated utterance.",
}
ACCEPTANCE = {
    "context_budget": {"max_chars": MAX_CHARS, "top_k": TOP_K},
    "protocol_errors": 0,
    "baseline_replay_mismatches": 0,
    "complete_case_count_delta_minimum": 0,
    "complete_gold_span_count_delta_minimum": 0,
    "case_regressions": "Every lost complete case and lost gold span must be listed; acceptance on aggregate metrics does not erase regressions.",
    "promotion": "Regression-set acceptance only; no production-default or generalization claim without separate unseen-meeting evaluation and answer-quality review.",
}


class ReadOnlyEmbeddingCache:
    """Exact stored float32 vectors; a cache miss fails, without any fallback."""

    def __init__(self, path: str | Path, fingerprint: str, dimension: int):
        if not fingerprint or type(dimension) is not int or dimension < 1:
            raise ValueError("A fingerprint and positive dimension are required")
        self.path = Path(path).resolve()
        self.fingerprint, self.dimension = fingerprint, dimension
        self.connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        self.connection.execute("PRAGMA query_only=ON")
        self.connection.execute("BEGIN")
        self.requests = self.misses = 0
        self.used: dict[str, str] = {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            digest = _sha256(text)
            self.requests += 1
            row = self.connection.execute(
                "SELECT vector FROM embedding_cache WHERE fingerprint=? AND text_hash=?",
                (self.fingerprint, digest),
            ).fetchone()
            if row is None:
                self.misses += 1
                raise EvaluationProtocolError(f"Missing exact cached vector for text SHA256 {digest}")
            blob = row[0]
            if len(blob) != self.dimension * 4:
                raise EvaluationProtocolError("Cached vector dimension mismatch")
            vector = list(struct.unpack(f"<{self.dimension}f", blob))
            if not all(math.isfinite(value) for value in vector) or not any(vector):
                raise EvaluationProtocolError("Cached vector must be finite and nonzero")
            self.used[digest] = _sha256(blob)
            vectors.append(vector)
        return vectors

    def identity(self) -> dict:
        return {
            "path": str(self.path), "fingerprint": self.fingerprint, "dimension": self.dimension,
            "mode": "SQLite mode=ro, query_only=ON, read transaction",
            "encoding": "float32-little-endian", "requested_vectors": self.requests,
            "unique_vectors_used": len(self.used), "cache_misses": self.misses,
            "used_text_hash_and_vector_hash_sha256": _canonical_hash(self.used),
            "network_requests": 0, "fabricated_vectors": 0,
        }

    def close(self) -> None:
        self.connection.close()


def freeze_sources(output: Path, protocol: dict) -> dict:
    """Reserve a new report and snapshot implementation before reading labels."""
    output = output.resolve()
    snapshot_root = output.with_suffix("")
    if output.exists() or snapshot_root.exists():
        raise FileExistsError("Iteration reports and source snapshots cannot be overwritten")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Directory creation is exclusive too: concurrent runs cannot own one report.
    snapshot_root.mkdir()
    source_root = snapshot_root / "source"
    source_root.mkdir()
    repository = Path(__file__).resolve().parents[2]
    files = list((repository / "src" / "meeting_agent").glob("*.py"))
    files += [repository / "scripts" / "run_retrieval_iteration.py", repository / "pyproject.toml"]
    manifest = {}
    for path in sorted(files):
        relative = path.relative_to(repository)
        raw = path.read_bytes()
        target = source_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        manifest[str(relative)] = _sha256(raw)
    record = {"frozen_at": datetime.now(UTC).isoformat(), "path": str(source_root),
              "files": manifest, "manifest_sha256": _canonical_hash(manifest), "protocol": protocol}
    (snapshot_root / "preregistration.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    with output.open("x", encoding="utf-8") as handle:
        json.dump({"status": "reserved", "source_snapshot": record}, handle, ensure_ascii=False)
    return record


def save_report(report: dict, output: Path) -> None:
    """Atomic checkpoint of an exclusively reserved report."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                     prefix=".retrieval-iteration-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    os.replace(temporary, output)


def validate_context(hierarchy: ChunkHierarchy, evidence: list[Chunk], candidates: list[dict],
                     *, meeting_id: str, filters: RetrievalFilters | None = None,
                     top_k: int = TOP_K, max_chars: int = MAX_CHARS,
                     candidate_limit: int = CANDIDATE_LIMIT) -> list[Chunk]:
    """Validate ranking, scope, verbatim offsets, metadata, lines and budgets."""
    eligible = {child.chunk_id: child for child in filter_chunks(hierarchy.children, filters)}
    ids = [row.get("chunk_id") for row in candidates]
    if (len(ids) > candidate_limit or len(ids) != len(set(ids))
            or any(identifier not in eligible for identifier in ids)
            or any(type(row.get("rank")) is not int or row["rank"] != rank
                   or not isinstance(row.get("score"), (int, float))
                   or isinstance(row.get("score"), bool) or not math.isfinite(row["score"])
                   for rank, row in enumerate(candidates, 1))):
        raise EvaluationProtocolError("Candidates violate ranked, filtered source scope")
    if len(evidence) > top_k or sum(len(chunk.text) for chunk in evidence) > max_chars:
        raise EvaluationProtocolError("Evidence exceeds the common context budget")
    segments = [segment for child in hierarchy.children for segment in child.segments]
    # Child segmentation can split a metadata segment. Re-merge identical
    # neighboring source metadata before comparing slices to either parent kind.
    from meeting_agent.chunking import _merge_segments
    segments = _merge_segments(segments)
    metadata_keys = ("speaker", "speakers", "timestamp_start", "timestamp_end", "topic", "segments")
    for chunk in evidence:
        if (chunk.meeting_id != meeting_id or not 0 <= chunk.char_start < chunk.char_end <= len(hierarchy.transcript)
                or chunk.text != hierarchy.transcript[chunk.char_start:chunk.char_end]
                or chunk.line_start != _line_number(hierarchy.transcript, chunk.char_start)
                or chunk.line_end != _line_number(hierarchy.transcript, chunk.char_end - 1)):
            raise EvaluationProtocolError("Evidence must retain authoritative source offsets and lines")
        expected = _aggregate(_clip_segments(segments, chunk.char_start, chunk.char_end))
        actual = chunk.model_dump()
        expected["segments"] = [segment.model_dump() for segment in expected["segments"]]
        # Normalize adjacent identical segments, since both representations are lossless.
        actual["segments"] = [segment.model_dump() for segment in _merge_segments(chunk.segments)]
        if any(actual[key] != expected[key] for key in metadata_keys):
            raise EvaluationProtocolError("Evidence source metadata changed")
    for left, right in zip(sorted(evidence, key=lambda chunk: chunk.char_start),
                           sorted(evidence, key=lambda chunk: chunk.char_start)[1:], strict=False):
        if left.char_end > right.char_start:
            raise EvaluationProtocolError("Evidence contains duplicate overlapping source characters")
    return [eligible[identifier] for identifier in ids]


def score_result(case: dict, hierarchy: ChunkHierarchy, candidates: list[dict],
                 evidence: list[Chunk], *, packing: dict, elapsed_ms: float,
                 filters: RetrievalFilters | None = None) -> dict:
    authoritative = validate_context(hierarchy, evidence, candidates,
                                     meeting_id=case["meeting_id"], filters=filters)
    # The first access to expected/gold by the arm occurs after output validation.
    return {"status": "ok", **_score(case, authoritative, evidence),
            **_context_efficiency(case, evidence), "packing": safe_packing(packing),
            "candidate_ranking_sha256": _canonical_hash(candidates),
            "observed_retrieval_ms": round(elapsed_ms, 3)}


def safe_packing(packing: dict) -> dict:
    """Allow structural diagnostics; never serialize source or query text."""
    scalars = ("packer_version", "policy", "temporal_intent", "context_chars", "top_k",
               "max_chars", "cropped_context_count", "candidate_count", "aspect_count",
               "window_count_before_merge", "window_count_after_merge", "merged_window_count",
               "packing_policy", "selection_utility", "beam_width", "parent_group_count",
               "context_alternative_count", "temporal_anchor_ids", "temporal_anchor_reasons",
               "utility_description", "source_chunk_count")
    selected_keys = ("chunk_id", "char_start", "char_end", "source_chunk_ids", "parent_ids",
                     "anchor_chunk_id", "candidate_rank", "cropped", "reason", "reasons",
                     "aspect_ids", "covered_aspect_ids", "score", "allocated_chars",
                     "original_parent", "selected_span", "anchor_core", "parent_char_start",
                     "parent_char_end", "temporal_reserved", "candidate_ranks", "selection_score")
    clean = {key: packing[key] for key in scalars if key in packing}
    clean["selected"] = [{key: item[key] for key in selected_keys if key in item}
                         for item in packing.get("selected", [])]
    for item in clean["selected"]:
        if "reasons" not in item:
            item["reasons"] = ["source_window_from_ranked_hits"]
            if item.get("cropped"):
                item["reasons"].append("context_budget_crop")
            if len(item.get("source_chunk_ids", [])) > 1:
                item["reasons"].append("multiple_candidate_hits_in_one_window")
            if set(item.get("source_chunk_ids", [])) & set(packing.get("temporal_anchor_ids", [])):
                item["reasons"].append("contains_relevant_temporal_anchor")
    # Aspects may contain actual query text; retain their hashes only.
    if "aspects" in packing:
        clean["aspects_sha256"] = _canonical_hash(packing["aspects"])
    return clean


def summarize_iteration(rows: list[dict], arm_names: list[str]) -> dict:
    """Scores, negatives and cluster-aware deltas reusable by later stages."""
    strategies = {}
    for arm in arm_names:
        summary = _summarize(rows, arm)
        summary.pop("mean_warm_retrieval_ms", None)
        valid = [row["arms"][arm] for row in rows if row["arms"][arm]["status"] == "ok"]
        summary["complete_case_count"] = sum(bool(row.get("context_all_evidence")) for row in valid)
        summary["complete_gold_span_count"] = sum(span["context"]["complete"] for row in valid for span in row["gold_spans"])
        summary["mean_observed_packing_ms"] = mean(row["observed_retrieval_ms"] for row in valid) if valid else None
        strategies[arm] = summary
    return strategies


def compare_arms(rows: list[dict], before: str, after: str) -> dict:
    paired = [row for row in rows if all(row["arms"][name]["status"] == "ok" for name in (before, after))]
    positive = [row for row in paired if row["answerable"]]
    metrics = {}
    for key in ("context_all_evidence", "context_span_recall", "candidate_span_recall_at_20",
                "gold_character_precision", "context_chars", "context_redundancy"):
        subset = [row for row in paired if row["arms"][before].get(key) is not None
                  and row["arms"][after].get(key) is not None]
        metrics[key] = _delta_stats(
            [row["arms"][after][key] - row["arms"][before][key] for row in subset],
            [row["group_id"] for row in subset],
        )
    wins, losses, spans = [], [], []
    for row in positive:
        old, new = row["arms"][before], row["arms"][after]
        if new["context_all_evidence"] and not old["context_all_evidence"]:
            wins.append(row["case_id"])
        if old["context_all_evidence"] and not new["context_all_evidence"]:
            losses.append(row["case_id"])
        gained, lost = [], []
        for left, right in zip(old["gold_spans"], new["gold_spans"], strict=True):
            if right["context"]["complete"] and not left["context"]["complete"]:
                gained.append(left["span_id"])
            if left["context"]["complete"] and not right["context"]["complete"]:
                lost.append(left["span_id"])
        spans.append({"case_id": row["case_id"], "gained_span_ids": gained, "lost_span_ids": lost})
    span_delta = sum(len(row["gained_span_ids"]) - len(row["lost_span_ids"]) for row in spans)
    no_errors = len(paired) == len(rows)
    return {"before": before, "after": after, "paired_case_count": len(paired),
            "excluded_case_ids": [row["case_id"] for row in rows if row not in paired],
            "metrics": metrics, "complete_case_wins": wins, "complete_case_losses": losses,
            "complete_case_count_delta": len(wins) - len(losses),
            "complete_gold_span_count_delta": span_delta, "case_span_changes": spans,
            "passes_regression_acceptance": no_errors and len(wins) >= len(losses) and span_delta >= 0,
            "production_promotion_approved": False}


def aggregate_iteration(report: dict) -> None:
    rows, arms = report["cases"], list(report["protocol"]["arms"])
    report["strategies"] = summarize_iteration(rows, arms)
    report["by_original_split"] = {split: summarize_iteration(
        [row for row in rows if row["benchmark_split"] == split], arms)
        for split in sorted({row["benchmark_split"] for row in rows})}
    report["negative_cases"] = [{"case_id": row["case_id"], "arms": {
        arm: {key: row["arms"][arm].get(key) for key in
              ("status", "context_nonempty", "context_chars", "context_window_count")}
        for arm in arms}} for row in rows if not row["answerable"]]
    report["comparisons"] = {name: compare_arms(rows, before, after)
                             for name, (before, after) in report["protocol"]["comparisons"].items()}


def _validate_reference(reference: dict, data: dict, dataset_sha256: str) -> None:
    protocol = reference["protocol"]
    if (reference.get("status") != "completed" or reference["dataset"]["sha256"] != dataset_sha256
            or protocol.get("mode") != "hybrid" or protocol.get("semantic_backend") != "embedding"
            or protocol.get("candidate_limit") != CANDIDATE_LIMIT or protocol.get("top_k") != TOP_K
            or protocol.get("max_context_chars") != MAX_CHARS or protocol.get("fallback") is not False
            or protocol.get("exact") is not True or protocol.get("query_policy") != "original_question_only"):
        raise EvaluationProtocolError("Baseline differs from the frozen hybrid, embedding, 20/6/6000 protocol")
    if ({row["case_id"] for row in reference["cases"]} != {row["case_id"] for row in data["cases"]}
            or len(reference["cases"]) != len(data["cases"])):
        raise EvaluationProtocolError("Iteration must include every baseline case, including negatives")


def evaluate_packing_round(
    dataset_path: str | Path, baseline_report_path: str | Path, cache_path: str | Path,
    output_path: str | Path, *, variants: tuple[str, ...] = PACKING_VARIANTS,
    progress_callback: Callable[[str], None] | None = None, embedder: Any = None,
    packer: Callable | None = None,
) -> dict:
    """Stage 1: reconstruct exact parents, replay exact ranks, vary assembly only."""
    if not variants or len(set(variants)) != len(variants) or any(name not in PACKING_VARIANTS for name in variants):
        raise ValueError("Select distinct supported packing variants")
    if packer is None:
        from meeting_agent.evidence_packing import pack_evidence_context
        packer = pack_evidence_context
    configs = {name: _arm_configs("embedding", MAX_CHARS)[name] for name in HIERARCHY_ARMS}
    input_hashes = {"dataset_sha256": _sha256(Path(dataset_path).read_bytes()),
                    "baseline_report_sha256": _sha256(Path(baseline_report_path).read_bytes())}
    arms = [f"{hierarchy}/{variant}" for hierarchy in HIERARCHY_ARMS for variant in ("baseline", *variants)]
    protocol = {
        "stage": 1, "changed_variable": "evidence assembly only", "arms": arms,
        "hierarchy_configs": {name: asdict(config) for name, config in configs.items()},
        "inputs_frozen_before_loading_labels": input_hashes,
        "comparisons": {f"{hierarchy}/{variant}": (f"{hierarchy}/baseline", f"{hierarchy}/{variant}")
                        for hierarchy in HIERARCHY_ARMS for variant in variants},
        "candidate_limit": CANDIDATE_LIMIT, "top_k": TOP_K, "max_context_chars": MAX_CHARS,
        "ranking": "exact saved ordered candidate IDs, ranks and scores; no retrieval rerun",
        "query_policy": "original question only; question-only aspects inside the packer",
        "fallback": False, "hypotheses": {name: HYPOTHESES[name] for name in variants},
        "acceptance": ACCEPTANCE, "data_role": "known regression data; historical dev and test both seen",
        "timing": "Observed local packing only; excludes hierarchy reconstruction and scoring; arm order rotates by case.",
        "bootstrap": "1000 deterministic group_id block-resampling draws; seed 20260915; descriptive only.",
        "parameter_tuning": "Policies frozen before this run; informed by earlier failures on this same known dataset.",
        "injected_embedder": embedder is not None,
    }
    for hierarchy in HIERARCHY_ARMS:
        for before, after in (("coalesced", "coverage"), ("coverage", "coverage_temporal")):
            if before in variants and after in variants:
                protocol["comparisons"][f"{hierarchy}/{before}_to_{after}"] = (
                    f"{hierarchy}/{before}", f"{hierarchy}/{after}")
    output = Path(output_path).resolve()
    snapshot = freeze_sources(output, protocol)
    report = {"protocol_version": PROTOCOL_VERSION, "status": "running", "protocol": protocol,
              "started_at": snapshot["frozen_at"], "source_snapshot": snapshot, "builds": [], "cases": [],
              "limitations": [
                  "Known regression cases are not an unseen holdout; historical split names are retained only for traceability.",
                  "Source-span coverage is not answer correctness or refusal accuracy.",
                  "Gold annotations specify one sufficient evidence set, not every equally valid passage.",
                  "Nonempty negative-case context is retrieval behavior, not measured answer hallucination.",
                  "Cached vectors preserve historical provider fingerprint; current remote model identity is not revalidated.",
                  "Small clustered samples yield descriptive bootstrap intervals, not a population generalization claim.",
              ]}
    progress = progress_callback or (lambda message: print(message, flush=True))
    owned = embedder is None
    try:
        raw = Path(baseline_report_path).read_bytes()
        reference = json.loads(raw)
        data, dataset_sha256 = _load_dataset(Path(dataset_path))
        _validate_reference(reference, data, dataset_sha256)
        if (dataset_sha256 != input_hashes["dataset_sha256"]
                or _sha256(raw) != input_hashes["baseline_report_sha256"]):
            raise EvaluationProtocolError("Input changed after source/protocol freeze")
        if any(asdict(config) != asdict(ChunkingConfig(**reference["protocol"]["arms"][name])) for name, config in configs.items()):
            raise EvaluationProtocolError("Baseline hierarchy differs from preregistered geometry")
        report["dataset"] = {"dataset_id": data.get("dataset_id"), "sha256": dataset_sha256,
                             "case_count": len(data["cases"]), "meeting_count": len(data["meetings"]),
                             "human_verified": data.get("human_verified") is True,
                             "role": "known regression"}
        report["baseline_report"] = {"path": str(Path(baseline_report_path).resolve()), "sha256": _sha256(raw)}
        report["embedding"] = {key: reference["embedding"][key] for key in
                               ("provider", "model", "digest", "dimension", "fingerprint") if key in reference["embedding"]}
        if owned:
            embedder = ReadOnlyEmbeddingCache(cache_path, reference["embedding"]["fingerprint"],
                                              reference["embedding"]["dimension"])
        sources = {row["meeting_id"]: row for row in data["meetings"]}
        builds = {(row["source_meeting_id"], row["arm"]): row for row in reference["builds"]}
        hierarchies = {}
        for identifier, source in sources.items():
            meeting = MeetingInput(title=source["title"], transcript=source["transcript"],
                                   segments=source.get("segments", []))
            for arm, config in configs.items():
                started = time.perf_counter()
                hierarchy = build_hierarchy(identifier, meeting.transcript, config=config,
                                            segments=meeting.segments, embedder=embedder)
                old = builds[identifier, arm]
                child_hash = _children_hash(hierarchy.children)
                parent_hash = _canonical_hash([(parent.char_start, parent.char_end) for parent in hierarchy.parents])
                if (old["status"] != "ready" or child_hash != old["children_sha256"]
                        or parent_hash != old["parent_intervals_sha256"]
                        or old["source_sha256"] != source["transcript_sha256"]):
                    raise EvaluationProtocolError("Historical child or parent hierarchy cannot be reproduced")
                hierarchies[identifier, arm] = hierarchy
                report["builds"].append({"meeting_id": identifier, "arm": arm, "status": "verified",
                                          "children_sha256": child_hash, "parent_intervals_sha256": parent_hash,
                                          "source_sha256": source["transcript_sha256"],
                                          "observed_build_ms": round((time.perf_counter() - started) * 1000, 3)})
            save_report(report, output)
            progress(f"Stage 1: rebuilt and verified {identifier}.")
        baseline_cases = {row["case_id"]: row for row in reference["cases"]}
        for position, case in enumerate(data["cases"]):
            old = baseline_cases[case["case_id"]]
            if (_sha256(case["question"]) != old["question_sha256"]
                    or _canonical_hash(case.get("retrieval_filters")) != old["filters_sha256"]):
                raise EvaluationProtocolError("Question or structured filter changed from baseline")
            meeting = sources[case["meeting_id"]]
            filters = RetrievalFilters.model_validate(case["retrieval_filters"]) if case.get("retrieval_filters") else None
            row = {"case_id": case["case_id"], "source_meeting_id": case["meeting_id"],
                   "group_id": meeting["group_id"], "benchmark_split": case["benchmark_split"],
                   "language": meeting["language"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer", "question_sha256": old["question_sha256"],
                   "filters_sha256": old["filters_sha256"], "arms": {}}
            for hierarchy_name in HIERARCHY_ARMS:
                hierarchy = hierarchies[case["meeting_id"], hierarchy_name]
                original = old["arms"][hierarchy_name]
                diagnostics = original["diagnostics"]
                candidates = diagnostics["candidate_ranks"]
                if (original["status"] != "ok" or _canonical_hash(candidates) != original["candidate_ranking_sha256"]
                        or diagnostics.get("fallback") is not False or diagnostics.get("actual_mode") != "hybrid"
                        or diagnostics.get("candidate_ids") != [item["chunk_id"] for item in candidates]
                        or diagnostics.get("candidate_limit") != CANDIDATE_LIMIT):
                    raise EvaluationProtocolError("Saved candidate rankings or no-fallback protocol changed")
                order = ["baseline", *variants]
                order = order[position % len(order):] + order[:position % len(order)]
                # Produce every context without passing labels to an arm.
                outputs = {}
                for variant in order:
                    started = time.perf_counter()
                    try:
                        if variant == "baseline":
                            evidence, packing = pack_parent_context(hierarchy, candidates, case["question"],
                                                                     top_k=TOP_K, max_chars=MAX_CHARS)
                        else:
                            evidence, packing = packer(hierarchy, candidates, case["question"],
                                                       top_k=TOP_K, max_chars=MAX_CHARS,
                                                       policy="coalesced" if variant == "coalesced" else "coverage",
                                                       temporal=variant == "coverage_temporal")
                        outputs[variant] = evidence, packing, (time.perf_counter() - started) * 1000
                    except Exception as error:
                        row["arms"][f"{hierarchy_name}/{variant}"] = {
                            "status": "error", "stage": "packing", "error_class": type(error).__name__}
                for variant, (evidence, packing, elapsed) in outputs.items():
                    key = f"{hierarchy_name}/{variant}"
                    try:
                        result = score_result(case, hierarchy, candidates, evidence, packing=packing,
                                              elapsed_ms=elapsed, filters=filters)
                        if variant == "baseline" and any(result[field] != original[field] for field in
                                ("evidence", "context_all_evidence", "context_span_recall", "context_chars", "context_window_count")):
                            raise EvaluationProtocolError("Historical baseline context replay mismatch")
                        row["arms"][key] = result
                    except Exception as error:
                        row["arms"][key] = {"status": "error", "stage": "scoring_or_protocol", "error_class": type(error).__name__}
            report["cases"].append(row)
            save_report(report, output)
            progress(f"Stage 1: case {position + 1}/{len(data['cases'])}; "
                     f"{sum(value['status'] == 'ok' for value in row['arms'].values())}/{len(arms)} valid arms.")
        aggregate_iteration(report)
        report["status"] = "completed" if all(value["status"] == "ok" for row in report["cases"] for value in row["arms"].values()) else "completed_with_errors"
        report["completed_at"] = datetime.now(UTC).isoformat()
        if hasattr(embedder, "identity"):
            report["cache"] = embedder.identity()
        report["baseline_replay_verified_count"] = sum(
            result["status"] == "ok" for row in report["cases"] for key, result in row["arms"].items() if key.endswith("/baseline"))
        save_report(report, output)
        return report
    except Exception as error:
        report.update(status="failed", error_class=type(error).__name__, completed_at=datetime.now(UTC).isoformat())
        save_report(report, output)
        raise
    finally:
        if owned and embedder is not None:
            embedder.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variants", nargs="+", choices=PACKING_VARIANTS, default=list(PACKING_VARIANTS))
    args = parser.parse_args()
    report = evaluate_packing_round(args.dataset, args.baseline, args.cache, args.output,
                                    variants=tuple(args.variants))
    print(json.dumps({"status": report["status"], "report": str(args.output)}, ensure_ascii=False))
    if report["status"] != "completed":
        raise SystemExit(1)
