"""Reproducible retrieval diagnostics; labels never enter the retriever."""

import hashlib
import json
import platform
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from meeting_agent import retrieval
from meeting_agent.schemas import Chunk

DEFAULT_DATA_PATH = Path(__file__).resolve().parents[2] / "data/eval/retrieval-v1.json"


def _load_dataset(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    data = json.loads(raw)
    meetings = data["meetings"]
    meeting_ids = [meeting["meeting_id"] for meeting in meetings]
    case_ids = [case["case_id"] for case in data["cases"]]
    if len(meeting_ids) != len(set(meeting_ids)) or len(case_ids) != len(set(case_ids)):
        raise ValueError("Meeting and case IDs must be unique")
    if not meetings or not data["cases"]:
        raise ValueError("Dataset must contain meetings and cases")
    for case in data["cases"]:
        if case["meeting_id"] not in meeting_ids:
            raise ValueError(f"Unknown meeting in {case['case_id']}")
        if not isinstance(case["answerable"], bool):
            raise ValueError("answerable must be a boolean")
        if bool(case["gold_quotes"]) != case["answerable"]:
            raise ValueError(f"Answerability and gold labels disagree: {case['case_id']}")
        if not isinstance(case["question"], str) or not case["question"].strip():
            raise ValueError("Questions must be nonempty strings")
        if any(not isinstance(quote, str) or not quote.strip() for quote in case["gold_quotes"]):
            raise ValueError("Gold quotes must be nonempty strings")
        if len(case["gold_quotes"]) != len(set(case["gold_quotes"])):
            raise ValueError("Duplicate gold quotes are not independent evidence")
    for field in ("chunk_max_chars", "top_k", "max_context_chars"):
        value = data["config"][field]
        if type(value) is not int or value <= 0:
            raise ValueError(f"{field} must be a positive integer")
    return data, hashlib.sha256(raw).hexdigest()


def _map_gold(case: dict[str, Any], chunks: list[Chunk]) -> list[dict[str, Any]]:
    """Require each exact gold quote to map unambiguously to one source chunk.

    Chunk recall coalesces multiple required quotes in the same source chunk.
    That chunk counts as retrieved only if *all* its gold quotes survive trimming.
    """
    mapped: list[dict[str, Any]] = []
    for quote in case["gold_quotes"]:
        matches = [chunk for chunk in chunks if quote in chunk.text]
        if len(matches) != 1 or matches[0].text.count(quote) != 1:
            raise ValueError(
                f"Gold quote must occur once in one chunk: {case['case_id']}. "
                "Check labels and chunk boundaries; do not silently discard evidence."
            )
        chunk = matches[0]
        start = chunk.char_start + chunk.text.index(quote)
        mapped.append({
            "chunk_id": chunk.chunk_id,
            "chunk_ordinal": chunk.ordinal,
            "quote": quote,
            "char_start": start,
            "char_end": start + len(quote),
        })
    return mapped


def _score_case(
    case: dict[str, Any], gold: list[dict[str, Any]], selected: list[Chunk]
) -> dict[str, Any]:
    by_chunk: dict[str, list[str]] = defaultdict(list)
    for item in gold:
        by_chunk[item["chunk_id"]].append(item["quote"])
    complete_ranks = [
        rank
        for rank, chunk in enumerate(selected, start=1)
        if chunk.chunk_id in by_chunk
        and all(quote in chunk.text for quote in by_chunk[chunk.chunk_id])
    ]
    covered_quotes = sum(
        any(chunk.chunk_id == item["chunk_id"] and item["quote"] in chunk.text
            for chunk in selected)
        for item in gold
    )
    answerable = case["answerable"]
    return {
        "case_id": case["case_id"],
        "meeting_id": case["meeting_id"],
        "question": case["question"],
        "tags": case.get("tags", []),
        "answerable": answerable,
        "gold": gold,
        "relevant_chunk_count": len(by_chunk),
        "retrieved": [
            {"rank": rank, "chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
             "char_start": chunk.char_start, "char_end": chunk.char_end,
             "context_chars": len(chunk.text), "text": chunk.text}
            for rank, chunk in enumerate(selected, start=1)
        ],
        "retrieved_chunk_count": len(selected),
        "context_chars": sum(len(chunk.text) for chunk in selected),
        "recall_at_k": len(complete_ranks) / len(by_chunk) if answerable else None,
        "reciprocal_rank": 1 / complete_ranks[0] if complete_ranks else 0.0 if answerable else None,
        "hit": bool(complete_ranks) if answerable else None,
        "all_evidence_hit": covered_quotes == len(gold) if answerable else None,
        "quote_recall": covered_quotes / len(gold) if answerable else None,
        "retrieval_rejected": not selected,
        "unanswerable_rejection": not selected if not answerable else None,
    }


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    positive = [row for row in results if row["answerable"]]
    negative = [row for row in results if not row["answerable"]]
    multi = [row for row in positive if len(row["gold"]) > 1]

    def average(rows: list[dict[str, Any]], key: str) -> float | None:
        return mean(float(row[key]) for row in rows) if rows else None

    return {
        "case_count": len(results),
        "answerable_count": len(positive),
        "unanswerable_count": len(negative),
        "multi_evidence_count": len(multi),
        "recall_at_k": average(positive, "recall_at_k"),
        "mrr": average(positive, "reciprocal_rank"),
        "hit_rate": average(positive, "hit"),
        "all_evidence_hit_rate": average(positive, "all_evidence_hit"),
        "quote_recall": average(positive, "quote_recall"),
        "multi_evidence_all_hit_rate": average(multi, "all_evidence_hit"),
        "unanswerable_rejection_rate": average(negative, "unanswerable_rejection"),
        "answerable_false_rejection_rate": average(positive, "retrieval_rejected"),
        "mean_context_chars": average(results, "context_chars"),
        "mean_retrieved_chunks": average(results, "retrieved_chunk_count"),
        "failed_evidence_case_ids": [row["case_id"] for row in positive if not row["all_evidence_hit"]],
        "false_accept_case_ids": [row["case_id"] for row in negative if not row["retrieval_rejected"]],
        "by_tag": {
            tag: {
                "case_count": len(tag_rows),
                "answerable_count": sum(row["answerable"] for row in tag_rows),
                "all_evidence_hit_rate": average(
                    [row for row in tag_rows if row["answerable"]], "all_evidence_hit"
                ),
                "unanswerable_rejection_rate": average(
                    [row for row in tag_rows if not row["answerable"]], "unanswerable_rejection"
                ),
            }
            for tag in sorted({tag for row in results for tag in row["tags"]})
            if (tag_rows := [row for row in results if tag in row["tags"]])
        },
    }


def evaluate(
    output_path: str | Path | None = None, *, data_path: str | Path | None = None
) -> dict[str, Any]:
    """Run fixed head/BM25 comparison without a model, API key, or network.

    ``data_path`` accepts another dataset with the same JSON structure. All
    labels are mapped after retrieval; only scoped chunks and the question are
    passed to ``retrieve``. This is a diagnostic fixture, not a held-out test set.
    """
    path = Path(data_path) if data_path is not None else DEFAULT_DATA_PATH
    data, digest = _load_dataset(path)
    config = data["config"]
    chunks_by_meeting = {
        meeting["meeting_id"]: retrieval.chunk_transcript(
            meeting["meeting_id"], meeting["transcript"], max_chars=config["chunk_max_chars"]
        )
        for meeting in data["meetings"]
    }
    strategies: dict[str, Any] = {}
    for strategy in ("head", "bm25"):
        rows: list[dict[str, Any]] = []
        for case in data["cases"]:
            chunks = chunks_by_meeting[case["meeting_id"]]
            selected = retrieval.retrieve(
                chunks, [case["question"]], top_k=config["top_k"],
                max_chars=config["max_context_chars"], strategy=strategy,
            )
            gold = _map_gold(case, chunks)
            rows.append(_score_case(case, gold, selected))
        strategies[strategy] = {"summary": _summarize(rows), "cases": rows}
    report = {
        "report_schema_version": 1,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "dataset_id": data["dataset_id"],
        "dataset_file": path.name,
        "dataset_sha256": digest,
        "retriever_source_sha256": hashlib.sha256(Path(retrieval.__file__).read_bytes()).hexdigest(),
        "evaluator_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "config": {
            **config,
            "bm25_min_score": retrieval.MIN_SCORE,
            "query_source": "original question only; no labels, model, or query rewrite",
            "budget_unit": "Python characters of chunk text; excludes prompts and metadata",
            "same_count_and_character_caps": True,
        },
        "meetings": [
            {"meeting_id": meeting["meeting_id"], "title": meeting["title"],
             "transcript_chars": len(meeting["transcript"]),
             "chunk_count": len(chunks_by_meeting[meeting["meeting_id"]])}
            for meeting in data["meetings"]
        ],
        "metric_definitions": {
            "recall_at_k": "Macro mean over answerable cases: fully covered relevant chunks / distinct gold chunks. All gold quotes mapped to a chunk must survive trimming.",
            "mrr": "Mean reciprocal rank of the first fully covered relevant chunk; answerable cases with no hit score zero.",
            "hit_rate": "Answerable cases with at least one fully covered relevant chunk / all answerable cases. One hit does not establish a changed decision.",
            "all_evidence_hit_rate": "Answerable cases where every required gold quote is present in actual retrieved text / all answerable cases.",
            "quote_recall": "Macro mean of covered gold quotes / required gold quotes, independent of coalescing within chunks.",
            "multi_evidence_all_hit_rate": "All required quotes covered among cases with more than one gold quote; old and new decisions are both required.",
            "unanswerable_rejection_rate": "No-answer cases receiving zero chunks / all no-answer cases. Measures retriever emptiness only, not model abstention.",
            "mean_context_chars": "Mean sum of actual retrieved text lengths over all cases, including zero for rejections. Equal caps do not imply equal consumed context.",
        },
        "strategies": strategies,
        "limitations": [
            "Small synthetic Chinese diagnostic fixture with shared templated background; not representative of real meeting or user distributions.",
            "Questions and labels are authored together and visible in the repository; this is not a blinded holdout and must not be used to tune a claimed test score.",
            "Exact-span retrieval metrics do not evaluate LLM semantic correctness, entailment, action extraction, task execution, or end-to-end user outcomes.",
            "No embeddings, reranker, model-driven query rewriting, or production user evaluation are implemented in this comparison.",
            "Character budget is not a token, latency, or cost budget; metadata and system prompts are excluded.",
            "The BM25 minimum score is an uncalibrated lexical heuristic; nonempty retrieval is not evidence that a question has an answer.",
            "Hit rate and MRR can be high while one of the two required decision-change quotes is missing; inspect all-evidence coverage and per-case results.",
        ],
    }
    if output_path is not None:
        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
