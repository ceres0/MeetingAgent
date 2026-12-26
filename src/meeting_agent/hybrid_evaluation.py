"""Frozen, source-offset retrieval comparisons with no planner or answer model.

Only the original question and scoped source chunks reach each retrieval arm.
Gold spans are scored afterwards. A complete span may require multiple adjacent
chunks: coverage is a union of source intervals, never a substring match.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from statistics import mean
from typing import Any

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import HYBRID_VERSION, RetrievalService
from meeting_agent.schemas import Chunk, MeetingInput
from meeting_agent.storage import Store
from meeting_agent.vector_index import CHUNKER_CONTRACT

MODES = ("bm25", "dense", "hybrid")
CANDIDATE_LIMIT = 20
TOP_K = 6
PROTOCOL_VERSION = "source-span-controlled-retrieval-v1"
_AMI_ID = re.compile(r"^(?:ami[-:])?([a-z]+\d+)[a-d]$", re.IGNORECASE)


class EvaluationDatasetError(ValueError):
    """The fixture does not satisfy its isolation or source evidence contract."""


class EvaluationProtocolError(ValueError):
    """A retrieval arm violated the fixed comparison or source contract."""


def _sha256(value: str | bytes) -> str:
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def _load_dataset(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
        meetings, cases = data["meetings"], data["cases"]
        if not isinstance(meetings, list) or not meetings or not isinstance(cases, list) or not cases:
            raise EvaluationDatasetError("Dataset requires nonempty meetings and cases.")
        by_id: dict[str, dict] = {}
        split_for_group: dict[str, str] = {}
        split_for_hash: dict[str, str] = {}
        for meeting in meetings:
            if meeting.get("visibility") not in {"public", "synthetic"}:
                raise EvaluationDatasetError("This comparison requires explicitly public or synthetic inputs.")
            identifier = meeting["meeting_id"]
            if not isinstance(identifier, str) or not identifier or identifier in by_id:
                raise EvaluationDatasetError("Meeting IDs must be nonempty and unique.")
            partition = meeting["benchmark_split"]
            if partition not in {"dev", "test"}:
                raise EvaluationDatasetError("Meeting benchmark_split must be dev or test.")
            transcript = meeting["transcript"]
            if not isinstance(transcript, str) or not transcript.strip():
                raise EvaluationDatasetError("Meeting transcript must be nonempty.")
            digest = _sha256(transcript)
            if meeting["transcript_sha256"] != digest:
                raise EvaluationDatasetError("Transcript SHA256 does not match source text.")
            group = meeting["group_id"]
            if not isinstance(group, str) or not group:
                raise EvaluationDatasetError("Meeting group_id is required.")
            if meeting.get("source_corpus") == "ami" or identifier.lower().startswith("ami-"):
                match = _AMI_ID.fullmatch(meeting.get("source_record_id", identifier))
                if not match or group.casefold() != ("ami:" + match[1]).casefold():
                    raise EvaluationDatasetError("AMI group_id must match the source meeting series.")
                group = group.casefold()
            for mapping, key in ((split_for_group, group), (split_for_hash, digest)):
                if key in mapping and mapping[key] != partition:
                    raise EvaluationDatasetError("Meeting groups or identical source text cross benchmark splits.")
                mapping[key] = partition
            if not isinstance(meeting.get("language"), str) or not meeting["language"]:
                raise EvaluationDatasetError("Meeting language is required.")
            by_id[identifier] = meeting
        seen: set[str] = set()
        for case in cases:
            identifier = case["case_id"]
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                raise EvaluationDatasetError("Case IDs must be nonempty and unique.")
            seen.add(identifier)
            meeting = by_id.get(case["meeting_id"])
            if meeting is None:
                raise EvaluationDatasetError("Case refers to an unknown meeting.")
            if case["benchmark_split"] != meeting["benchmark_split"]:
                raise EvaluationDatasetError("Case split does not match its meeting split.")
            if case.get("language", meeting["language"]) != meeting["language"]:
                raise EvaluationDatasetError("Case language does not match its meeting language.")
            if not isinstance(case["question"], str) or not case["question"].strip():
                raise EvaluationDatasetError("Case question must be nonempty.")
            tags = case.get("tags", [])
            if (not isinstance(tags, list) or any(not isinstance(tag, str) or not tag for tag in tags)
                    or len(set(tags)) != len(tags)):
                raise EvaluationDatasetError("Case tags must be unique nonempty strings.")
            expected = case["expected"]
            answer_type = expected["type"]
            spans = expected["gold_spans"]
            if answer_type not in {"answer", "abstain"} or not isinstance(spans, list):
                raise EvaluationDatasetError("Expected type must explicitly be answer or abstain with gold_spans.")
            if bool(spans) != (answer_type == "answer"):
                raise EvaluationDatasetError("Answer cases need gold spans; abstain cases must have none.")
            seen_spans: set[tuple[int, int]] = set()
            for span in spans:
                start, end, quote = span["char_start"], span["char_end"], span["quote"]
                if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(meeting["transcript"])
                        or not isinstance(quote, str) or not quote.strip()
                        or meeting["transcript"][start:end] != quote):
                    raise EvaluationDatasetError("Gold span must exactly match its source character interval.")
                if (start, end) in seen_spans:
                    raise EvaluationDatasetError("Duplicate gold spans are not independent evidence.")
                seen_spans.add((start, end))
        return data, _sha256(raw)
    except EvaluationDatasetError:
        raise
    except (KeyError, TypeError, ValueError):
        # Do not expose questions, transcripts or supplied expected facts in an
        # exception, including when a malformed fixture contains private data.
        raise EvaluationDatasetError("Invalid hybrid evaluation dataset schema.") from None


def _interval_coverage(start: int, end: int, chunks: list[Chunk]) -> dict:
    """Union the intersections with the target interval, preserving source IDs."""
    supporting = [chunk for chunk in chunks if chunk.char_start < end and chunk.char_end > start]
    intervals = sorted((max(start, chunk.char_start), min(end, chunk.char_end)) for chunk in supporting)
    merged: list[list[int]] = []
    for low, high in intervals:
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    covered_chars = sum(high - low for low, high in merged)
    return {
        "complete": covered_chars == end - start,
        "covered_chars": covered_chars, "span_chars": end - start,
        "covered_intervals": merged,
        "supporting_chunk_ids": [chunk.chunk_id for chunk in supporting],
    }


def _validate_result(
    chunks: list[Chunk], evidence: list[Chunk], diagnostics: dict, mode: str,
    meeting_id: str, transcript: str, max_chars: int, question: str,
) -> list[Chunk]:
    if (diagnostics.get("fallback") is not False or diagnostics.get("actual_mode") != mode
            or diagnostics.get("requested_mode") != mode
            or diagnostics.get("profile") != "controlled_common_packer"
            or diagnostics.get("candidate_limit") != CANDIDATE_LIMIT
            or diagnostics.get("rrf_constant") != 60 or diagnostics.get("exact") is not True):
        raise EvaluationProtocolError("Retrieval arm violated the controlled no-fallback protocol.")
    routes = diagnostics.get("query_routes")
    if (not isinstance(routes, list) or len(routes) != 1 or not isinstance(routes[0], dict)
            or routes[0].get("query") != question or routes[0].get("weight") != 1.0):
        raise EvaluationProtocolError("Every arm must use only the same original question.")
    ids = diagnostics.get("candidate_ids")
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    if (not isinstance(ids, list) or len(ids) > CANDIDATE_LIMIT
            or any(not isinstance(identifier, str) or identifier not in by_id for identifier in ids)
            or len(set(ids)) != len(ids)):
        raise EvaluationProtocolError("Candidate IDs must be unique authoritative source chunks.")
    ranks = diagnostics.get("candidate_ranks")
    if (not isinstance(ranks, list) or len(ranks) != len(ids)
            or any(not isinstance(row, dict) or row.get("chunk_id") != identifier
                   or type(row.get("rank")) is not int or row["rank"] != rank
                   for rank, (identifier, row) in enumerate(zip(ids, ranks, strict=True), start=1))):
        raise EvaluationProtocolError("Candidate ranks must match the ordered candidate IDs.")
    if not isinstance(evidence, list) or len(evidence) > TOP_K:
        raise EvaluationProtocolError("Evidence exceeds the common context window count.")
    for chunk in evidence:
        if (not isinstance(chunk, Chunk) or chunk.meeting_id != meeting_id
                or type(chunk.char_start) is not int or type(chunk.char_end) is not int
                or not 0 <= chunk.char_start < chunk.char_end <= len(transcript)
                or chunk.text != transcript[chunk.char_start:chunk.char_end]):
            raise EvaluationProtocolError("Evidence must be a verbatim interval of the authoritative meeting.")
    if sum(len(chunk.text) for chunk in evidence) > max_chars:
        raise EvaluationProtocolError("Evidence exceeds the common character budget.")
    return [by_id[identifier] for identifier in ids]


def _score(case: dict, candidates: list[Chunk], evidence: list[Chunk]) -> dict:
    positive = case["expected"]["type"] == "answer"
    spans = []
    for ordinal, gold in enumerate(case["expected"]["gold_spans"], start=1):
        start, end = gold["char_start"], gold["char_end"]
        candidate_coverage = _interval_coverage(start, end, candidates)
        completion_rank = next((rank for rank in range(1, len(candidates) + 1)
                                if _interval_coverage(start, end, candidates[:rank])["complete"]), None)
        spans.append({
            "span_id": ordinal, "char_start": start, "char_end": end,
            "quote_sha256": _sha256(gold["quote"]),
            "candidate": {**candidate_coverage, "complete_at_prefix_rank": completion_rank},
            "context": _interval_coverage(start, end, evidence),
        })
    complete_ranks = [span["candidate"]["complete_at_prefix_rank"] for span in spans
                      if span["candidate"]["complete_at_prefix_rank"] is not None]
    return {
        "gold_spans": spans,
        "candidate_count": len(candidates), "context_window_count": len(evidence),
        "context_chars": sum(len(chunk.text) for chunk in evidence),
        "context_nonempty": bool(evidence),
        "candidate_span_recall_at_20": mean(span["candidate"]["complete"] for span in spans) if positive else None,
        "context_span_recall": mean(span["context"]["complete"] for span in spans) if positive else None,
        "candidate_all_evidence": all(span["candidate"]["complete"] for span in spans) if positive else None,
        "context_all_evidence": all(span["context"]["complete"] for span in spans) if positive else None,
        "first_complete_gold_reciprocal_rank": (1 / min(complete_ranks) if complete_ranks else 0.0) if positive else None,
        "evidence": [{"chunk_id": chunk.chunk_id, "char_start": chunk.char_start,
                      "char_end": chunk.char_end, "text_sha256": _sha256(chunk.text)} for chunk in evidence],
    }


def _stats(embedder: Any) -> dict:
    try:
        stats = embedder.stats()
        return {key: value for key, value in stats.items()
                if isinstance(key, str) and type(value) in (int, float) and math.isfinite(value)}
    except Exception:
        return {}


def _delta(before: dict, after: dict) -> dict:
    return {key: round(after[key] - before[key], 6) for key in before.keys() & after.keys()}


def _clean_diagnostics(diagnostics: dict) -> dict:
    # Explicit allowlist: provider text, source text and query text never enter
    # a report intended for version control. Full questions remain in data/local.
    fields = (
        "strategy_version", "requested_mode", "actual_mode", "fallback", "profile", "exact",
        "candidate_limit", "rrf_constant", "candidate_ids", "retrieval_ms",
        "packer_version", "temporal_intent", "context_chars", "source_ordinals",
    )
    clean = {key: diagnostics[key] for key in fields if key in diagnostics}
    clean["candidate_ranks"] = [{key: row[key] for key in ("chunk_id", "rank", "score") if key in row}
                                 for row in diagnostics["candidate_ranks"]]
    clean["selected"] = [{key: row[key] for key in (
        "chunk_id", "char_start", "char_end", "source_chunk_ids",
    ) if key in row} for row in diagnostics.get("selected", [])]
    clean["query_routes"] = [{
        "query_sha256": _sha256(route["query"]), "weight": route["weight"],
        "bm25_ids": route["bm25_ids"], "dense_ids": route["dense_ids"],
    } for route in diagnostics.get("query_routes", [])]
    return clean


def _summarize(rows: list[dict], mode: str) -> dict:
    successful = [row for row in rows if row["arms"][mode]["status"] == "ok"]
    positive = [row for row in successful if row["answerable"]]
    negative = [row for row in successful if not row["answerable"]]

    def average(items: list[dict], key: str) -> float | None:
        values = [row["arms"][mode][key] for row in items if row["arms"][mode].get(key) is not None]
        return mean(values) if values else None

    return {
        "case_count": len(rows), "success_count": len(successful), "error_count": len(rows) - len(successful),
        "answerable_count": sum(row["answerable"] for row in rows),
        "evaluated_answerable_count": len(positive), "evaluated_abstain_count": len(negative),
        "candidate_macro_span_recall_at_20": average(positive, "candidate_span_recall_at_20"),
        "context_macro_span_recall": average(positive, "context_span_recall"),
        "candidate_all_evidence_rate": average(positive, "candidate_all_evidence"),
        "context_all_evidence_rate": average(positive, "context_all_evidence"),
        "first_complete_gold_mrr_at_20": average(positive, "first_complete_gold_reciprocal_rank"),
        "abstain_nonempty_context_rate": average(negative, "context_nonempty"),
        "mean_context_chars": average(successful, "context_chars"),
        "mean_warm_retrieval_ms": average(successful, "warm_retrieval_ms"),
        "error_case_ids": [row["case_id"] for row in rows if row["arms"][mode]["status"] != "ok"],
    }


def _aggregate(report: dict) -> None:
    rows = report["cases"]
    report["strategies"] = {}
    for mode in MODES:
        summaries = {"summary": _summarize(rows, mode)}
        for output_key, row_key in (("by_split", "benchmark_split"), ("by_language", "language")):
            summaries[output_key] = {value: _summarize([row for row in rows if row[row_key] == value], mode)
                                     for value in sorted({row[row_key] for row in rows})}
        summaries["by_tag"] = {tag: _summarize([row for row in rows if tag in row["tags"]], mode)
                               for tag in sorted({tag for row in rows for tag in row["tags"]})}
        report["strategies"][mode] = summaries
    paired = [row for row in rows if all(row["arms"][mode]["status"] == "ok" for mode in MODES)]
    report["paired_comparison"] = {
        "case_count": len(paired), "case_ids": [row["case_id"] for row in paired],
        "strategies": {mode: _summarize(paired, mode) for mode in MODES},
        "note": "Only cases successful in every arm enter this paired comparison; failures remain separately visible.",
    }


def _save(report: dict, output_path: Path) -> None:
    _aggregate(report)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".hybrid-eval-",
                                     suffix=".json", dir=output_path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    os.replace(temporary, output_path)


def evaluate_hybrid(
    dataset_path: str | Path, output_path: str | Path, settings: Settings, *, split: str = "all",
    store: Store | None = None, retrieval_service: RetrievalService | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> dict:
    """Evaluate frozen dev/test cases without tuning, fallback, planner or LLM.

    Query embedding is timed once before all three arms. Dense/hybrid timing is
    published as warm only when cache counters verify it; unexpected inference
    or cache misses in those arms are protocol errors. BM25 always runs even if
    the embedding provider or index is unavailable.
    """
    if split not in {"all", "dev", "test"}:
        raise EvaluationDatasetError("split must be all, dev or test.")
    data, dataset_sha256 = _load_dataset(Path(dataset_path))
    selected_cases = [case for case in data["cases"] if split == "all" or case["benchmark_split"] == split]
    if not selected_cases:
        raise EvaluationDatasetError("Selected split has no cases.")
    selected_ids = {case["meeting_id"] for case in selected_cases}
    meetings = {meeting["meeting_id"]: meeting for meeting in data["meetings"] if meeting["meeting_id"] in selected_ids}
    evaluation_settings = settings.model_copy(update={
        "retrieval_candidates": CANDIDATE_LIMIT, "vector_exact": True, "retrieval_fallback": False,
        "retrieval_structure": "legacy",
    })
    evaluation_settings.data_dir.mkdir(parents=True, exist_ok=True)
    owned_store, owned_retriever = store is None, retrieval_service is None
    database = store if store is not None else Store(evaluation_settings.data_dir / "hybrid-evaluation.db")
    retriever = retrieval_service if retrieval_service is not None else RetrievalService(evaluation_settings)
    workspace = "eval-" + dataset_sha256[:16]
    report_path = Path(output_path)
    progress = progress_callback if progress_callback is not None else lambda message: print(message, flush=True)
    source_dir = Path(__file__).parent
    report = {
        "protocol_version": PROTOCOL_VERSION, "status": "running",
        "started_at": datetime.now(UTC).isoformat(), "workspace_id": workspace,
        "dataset": {"dataset_id": data.get("dataset_id"), "sha256": dataset_sha256,
                    "selected_split": split, "total_meeting_count": len(data["meetings"]),
                    "total_case_count": len(data["cases"]), "selected_meeting_count": len(meetings),
                    "selected_case_count": len(selected_cases),
                    "annotation_provenance": data.get("annotation_provenance", "unspecified"),
                    "human_verified": data.get("human_verified") is True,
                    "frozen_before_retrieval_results": data.get("frozen_before_retrieval_results") is True,
                    "isolation_validated": True},
        "protocol": {"modes": list(MODES), "query_policy": "original_question_only", "planned_queries": [],
                     "candidate_limit": CANDIDATE_LIMIT, "rrf_constant": 60, "exact": True,
                     "top_k": TOP_K, "max_context_chars": evaluation_settings.max_context_chars,
                     "fallback": False, "common_packer": "shared-whole-context-v1",
                     "strategy_version": HYBRID_VERSION, "chunker_contract": CHUNKER_CONTRACT,
                     "bm25_baseline": "controlled_common_packer; not the existing enhanced online BM25 workflow",
                     "parameter_tuning": "none; dev and test use the same frozen protocol",
                     "timing": "Query prewarm embedding is separate. Warm retrieval includes metadata/cache/search/packing overhead; excludes query inference and is not cold end-to-end latency."},
        "configuration": {"qdrant_url": evaluation_settings.qdrant_url,
                          "qdrant_collection": evaluation_settings.qdrant_collection,
                          "qdrant_server_version": None,
                          "ollama_url": evaluation_settings.ollama_url,
                          "embedding_model": evaluation_settings.embedding_model,
                          "embedding_dimension": evaluation_settings.embedding_dimension,
                          "embedding_batch_size": evaluation_settings.embedding_batch_size,
                          "embedding_num_gpu": evaluation_settings.embedding_num_gpu},
        "runtime": {"python": platform.python_version(), "httpx": version("httpx")},
        "source_sha256": {name: _sha256((source_dir / name).read_bytes()) for name in (
            "hybrid_evaluation.py", "hybrid_retrieval.py", "retrieval.py", "embeddings.py", "vector_index.py",
            "storage.py", "schemas.py", "config.py",
        )},
        "limitations": [
            "Small purposive source-checked fixture; these retrieval metrics are not production answer accuracy.",
            "Gold spans are one annotated sufficient evidence set, not every semantically equivalent passage.",
            "Strict complete-span coverage can miss useful partial or alternative evidence.",
            "Abstain nonempty-context rate measures retrieval behavior, not answer error or refusal accuracy.",
            "Errors are excluded from metric denominators and separately reported; compare paired successful cases.",
            "No answer model, planner, semantic answer judge or test-driven parameter changes are used.",
            "Reports omit questions, quoted evidence and transcript text; source detail remains in the local fixture.",
        ],
        "embedding": None, "embedding_error": None, "builds": [], "cases": [],
    }
    runtime_meetings: dict[str, tuple[str, list[Chunk], str | None]] = {}
    embedder = None
    try:
        try:
            embedder = retriever.embedder
            info = embedder.info()
            report["embedding"] = {key: info[key] for key in (
                "provider", "model", "digest", "dimension", "fingerprint", "normalization",
                "truncate", "options", "request_version", "cache_enabled",
            ) if key in info}
        except Exception as error:
            report["embedding_error"] = type(error).__name__
        _save(report, report_path)
        for position, (source_id, meeting) in enumerate(meetings.items(), start=1):
            started = time.perf_counter()
            build_row = {"source_meeting_id": source_id, "benchmark_split": meeting["benchmark_split"],
                         "group_id": meeting["group_id"], "source_sha256": meeting["transcript_sha256"]}
            try:
                saved, created = database.import_meeting(
                    workspace, "hybrid-eval:" + dataset_sha256 + ":" + source_id,
                    MeetingInput(title=meeting["title"], meeting_date=meeting.get("meeting_date"),
                                 transcript=meeting["transcript"]),
                )
                runtime_id = saved["meeting_id"]
                chunks = database.get_chunks(workspace, runtime_id)
                build_row.update({"runtime_meeting_id": runtime_id, "import_created": created, "chunk_count": len(chunks)})
                runtime_meetings[source_id] = (runtime_id, chunks, None)
                built = retriever.index_meeting(workspace, runtime_id, chunks)
                if built.get("status") != "ready":
                    raise EvaluationProtocolError("Index builder did not return ready.")
                build_row.update({"status": "ready", "index": {key: built[key] for key in (
                    "index_version", "embedding_fingerprint", "chunks_sha256", "chunk_count", "reused",
                    "collection", "dimension", "status", "updated_at",
                ) if key in built}})
            except Exception as error:
                build_row.update({"status": "error", "error_class": type(error).__name__})
                if source_id in runtime_meetings:
                    runtime_id, chunks, _ = runtime_meetings[source_id]
                    runtime_meetings[source_id] = (runtime_id, chunks, type(error).__name__)
            build_row["build_ms"] = round((time.perf_counter() - started) * 1000, 3)
            report["builds"].append(build_row)
            _save(report, report_path)
            progress(f"Hybrid evaluation: meeting {position}/{len(meetings)} {build_row['status']}.")
        for position, case in enumerate(selected_cases, start=1):
            meeting = meetings[case["meeting_id"]]
            row = {"case_id": case["case_id"], "source_meeting_id": case["meeting_id"],
                   "benchmark_split": case["benchmark_split"], "language": meeting["language"],
                   "group_id": meeting["group_id"], "tags": case.get("tags", []),
                   "answerable": case["expected"]["type"] == "answer",
                   "question_sha256": _sha256(case["question"]), "arms": {}}
            before = _stats(embedder)
            started = time.perf_counter()
            try:
                if embedder is None:
                    raise EvaluationProtocolError("Query embedding provider is unavailable.")
                embedder.embed([case["question"]])
                row["query_embedding"] = {"status": "ok"}
            except Exception as error:
                row["query_embedding"] = {"status": "error", "error_class": type(error).__name__}
            row["query_embedding"].update({
                "query_embedding_ms": round((time.perf_counter() - started) * 1000, 3),
                "cache_delta": _delta(before, _stats(embedder)),
            })
            for mode in MODES:
                arm_started = time.perf_counter()
                arm_before = _stats(embedder)
                try:
                    if case["meeting_id"] not in runtime_meetings:
                        raise EvaluationProtocolError("Source meeting import failed.")
                    runtime_id, chunks, index_error = runtime_meetings[case["meeting_id"]]
                    if mode != "bm25" and index_error:
                        row["arms"][mode] = {"status": "error", "stage": "index_build", "error_class": index_error}
                        continue
                    if mode != "bm25" and row["query_embedding"]["status"] != "ok":
                        row["arms"][mode] = {"status": "error", "stage": "query_embedding",
                                             "error_class": row["query_embedding"]["error_class"]}
                        continue
                    evidence, diagnostics = retriever.controlled(
                        workspace, runtime_id, chunks, case["question"], [], mode=mode,
                        top_k=TOP_K, max_chars=evaluation_settings.max_context_chars,
                    )
                    elapsed = round((time.perf_counter() - arm_started) * 1000, 3)
                    cache_delta = _delta(arm_before, _stats(embedder))
                    if mode != "bm25" and any(cache_delta.get(key, 0) > 0 for key in ("model_requests", "cache_misses", "embedded_texts")):
                        raise EvaluationProtocolError("A warmed retrieval arm unexpectedly ran query inference.")
                    cache_verified = mode == "bm25" or (cache_delta.get("cache_hits", 0) >= 1)
                    candidates = _validate_result(chunks, evidence, diagnostics, mode, runtime_id,
                                                  meeting["transcript"], evaluation_settings.max_context_chars,
                                                  case["question"])
                    row["arms"][mode] = {
                        "status": "ok", **_score(case, candidates, evidence),
                        "warm_retrieval_ms": elapsed if cache_verified else None,
                        "observed_retrieval_ms": elapsed, "warm_cache_verified": cache_verified,
                        "cache_delta": cache_delta, "diagnostics": _clean_diagnostics(diagnostics),
                    }
                except Exception as error:
                    row["arms"][mode] = {"status": "error", "stage": "retrieval_or_protocol",
                                         "error_class": type(error).__name__,
                                         "observed_retrieval_ms": round((time.perf_counter() - arm_started) * 1000, 3)}
            report["cases"].append(row)
            _save(report, report_path)
            progress(f"Hybrid evaluation: case {position}/{len(selected_cases)} " +
                     " ".join(f"{mode}={row['arms'][mode]['status']}" for mode in MODES) + ".")
        report["status"] = "completed"
        report["completed_at"] = datetime.now(UTC).isoformat()
        report["embedding_stats"] = _stats(embedder)
        _save(report, report_path)
        return report
    finally:
        if owned_retriever:
            retriever.close()
        if owned_store:
            database.close()
