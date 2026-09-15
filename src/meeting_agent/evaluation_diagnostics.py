"""Evidence-based failure attribution and offline packing diagnosis.

Gold text is used only after retrieval, to score source intervals. It never
changes ranking or packing. Missing semantic review stays unknown; a literal
word mismatch is not evidence of a generation error.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from statistics import mean
from typing import Any

from meeting_agent.hybrid_retrieval import pack_context
from meeting_agent.retrieval import _TEMPORAL_QUESTION, _coalesce_context, chunk_transcript
from meeting_agent.schemas import Chunk

DIAGNOSTICS_VERSION = "source-span-diagnosis-v1"


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _chunk_dict(value: Chunk | dict) -> dict:
    return value.model_dump() if isinstance(value, Chunk) else value


def _union(intervals: list[tuple[int, int]]) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def _coverage(start: int, end: int, chunks: list[dict] | None) -> dict:
    if chunks is None:
        return {"complete": None, "covered_chars": None, "covered_intervals": [],
                "missing_intervals": None, "supporting_chunk_ids": []}
    supporting = [c for c in chunks if c["char_start"] < end and c["char_end"] > start]
    intervals = _union([(max(start, c["char_start"]), min(end, c["char_end"]))
                        for c in supporting])
    missing, cursor = [], start
    for low, high in intervals:
        if cursor < low:
            missing.append([cursor, low])
        cursor = high
    if cursor < end:
        missing.append([cursor, end])
    return {"complete": not missing, "covered_chars": sum(b - a for a, b in intervals),
            "covered_intervals": intervals, "missing_intervals": missing,
            "supporting_chunk_ids": [c.get("chunk_id") for c in supporting]}


def _valid_intervals(items: Any, transcript: str | None) -> list[dict] | None:
    if not isinstance(items, list):
        return None
    result = []
    for item in items:
        item = _chunk_dict(item)
        if not isinstance(item, dict):
            return None
        start, end = item.get("char_start"), item.get("char_end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            return None
        if transcript is not None:
            if end > len(transcript):
                return None
            source = transcript[start:end]
            if "text" in item and item["text"] != source:
                return None
            if "text_sha256" in item and item["text_sha256"] != hashlib.sha256(source.encode()).hexdigest():
                return None
        result.append(item)
    return result


def _gold_spans(expected: dict, transcript: str | None) -> list[dict]:
    explicit = expected.get("gold_spans")
    if not explicit:
        explicit = [{"quote": quote} for quote in expected.get("gold_quotes", [])]
    output = []
    for index, raw in enumerate(explicit, start=1):
        quote = raw.get("quote")
        start, end = raw.get("char_start"), raw.get("char_end")
        problem = None
        if type(start) is not int or type(end) is not int:
            if transcript is None:
                problem = "source_text_unavailable_for_quote_offsets"
            elif not isinstance(quote, str) or not quote:
                problem = "invalid_gold_quote"
            else:
                start = transcript.find(quote)
                if start < 0:
                    problem = "gold_quote_absent_from_source"
                elif transcript.find(quote, start + 1) >= 0:
                    problem = "ambiguous_quote_requires_explicit_source_offsets"
                else:
                    end = start + len(quote)
        if problem is None and not 0 <= start < end:
            problem = "invalid_gold_offsets"
        if problem is None and transcript is not None:
            if end > len(transcript) or (quote is not None and transcript[start:end] != quote):
                problem = "gold_span_source_mismatch"
            else:
                quote = transcript[start:end]
        quote_digest = hashlib.sha256(quote.encode()).hexdigest() if isinstance(quote, str) else None
        if problem is None and "quote_sha256" in raw:
            if quote_digest is None:
                problem = "gold_span_sha256_unverifiable_without_source"
            elif raw["quote_sha256"] != quote_digest:
                problem = "gold_span_sha256_mismatch"
        output.append({"span_id": index, "char_start": start, "char_end": end,
                       "quote": quote, "quote_sha256": quote_digest or raw.get("quote_sha256"),
                       "source_verified": problem is None and transcript is not None,
                       "resolution_error": problem})
    return output


def _retrieval_diagnostics(row: dict) -> dict:
    result = _dict(row.get("result"))
    if isinstance(result.get("retrieval_diagnostics"), dict):
        return result["retrieval_diagnostics"]
    if isinstance(row.get("diagnostics"), dict):
        return row["diagnostics"]
    for event in reversed(row.get("events") or []):
        if event.get("event", event.get("kind", event.get("type"))) == "retrieval.selected":
            return _dict(event.get("data"))
    return {}


def diagnose_case(
    row: dict, *, transcript: str | None = None, chunks: list[Chunk | dict] | None = None,
    max_context_chars: int | None = None, top_k: int | None = None,
    include_quotes: bool = False, semantic_review: dict | None = None,
) -> dict:
    """Diagnose one end-to-end row or normalized historical retrieval arm.

    Pass authoritative transcript/chunks to resolve quotes and candidate IDs.
    Missing candidate telemetry, ambiguous quotes, and semantic quality are
    explicitly unknown. Adjacent windows cover a span by interval union; a gap
    or a repeated quote elsewhere cannot silently count as source coverage.
    """
    result, audit = _dict(row.get("result")), _dict(row.get("audit"))
    expected_type = _dict(row.get("expected")).get("type")
    answerable = expected_type in {"answer", "actions"}
    diagnostics = _retrieval_diagnostics(row)
    source_chunks = _valid_intervals(chunks, transcript) if chunks is not None else None
    evidence = _valid_intervals(result.get("evidence", row.get("evidence")), transcript)
    candidates = None
    candidate_ids = diagnostics.get("candidate_ids")
    if (isinstance(candidate_ids, list) and all(isinstance(i, str) for i in candidate_ids)
            and source_chunks is not None):
        by_id = {c.get("chunk_id"): c for c in source_chunks}
        if (len(set(candidate_ids)) == len(candidate_ids)
                and all(identifier in by_id for identifier in candidate_ids)):
            candidates = [by_id[identifier] for identifier in candidate_ids]
    elif "candidates" in diagnostics:
        candidates = _valid_intervals(diagnostics["candidates"], transcript)
    source_meeting_ids = {c.get("meeting_id") for c in source_chunks or [] if c.get("meeting_id")}
    if len(source_meeting_ids) > 1:
        candidates, evidence = None, None
    elif source_meeting_ids and evidence is not None:
        if any(c.get("meeting_id") and c["meeting_id"] not in source_meeting_ids for c in evidence):
            evidence = None
    spans = _gold_spans(_dict(row.get("expected")), transcript)
    findings, unknowns, labels = [], [], set()
    if candidates is None:
        unknowns.append("candidate_source_intervals_unavailable_or_invalid")
    if evidence is None:
        unknowns.append("context_source_intervals_unavailable_or_invalid")
    for span in spans:
        if span["resolution_error"]:
            unknowns.append(span["resolution_error"])
            span.update({"candidate": _coverage(0, 1, None), "context": _coverage(0, 1, None)})
        else:
            start, end = span["char_start"], span["char_end"]
            span["candidate"] = _coverage(start, end, candidates)
            span["context"] = _coverage(start, end, evidence)
            span["candidate"]["complete_at_prefix_rank"] = next(
                (rank for rank in range(1, len(candidates or []) + 1)
                 if _coverage(start, end, candidates[:rank])["complete"]), None)
            if span["candidate"]["complete"] is False:
                labels.add("retrieval_missing")
                findings.append({"label": "retrieval_missing", "span_id": span["span_id"],
                                 "basis": "annotated_source_span_not_fully_present_in_candidates"})
            if span["candidate"]["complete"] is True and span["context"]["complete"] is False:
                labels.add("context_loss")
                findings.append({"label": "context_loss", "span_id": span["span_id"],
                                 "basis": "candidate_contains_gold_span_but_final_context_does_not"})
        if not include_quotes:
            span.pop("quote", None)

    def all_evidence(stage: str) -> bool | None:
        values = [span[stage]["complete"] for span in spans]
        return all(values) if values and None not in values else None

    status = row.get("status")
    error = _dict(row.get("error"))
    error_class = row.get("error_class") or error.get("error_class", error.get("type"))
    usage = list(result.get("usage") or [])
    usage.extend(_dict(event.get("data")) for event in row.get("events") or []
                 if event.get("event", event.get("kind", event.get("type"))) == "model.usage")
    failed_usage = [u for u in usage if u.get("outcome") == "failed"]
    provider_codes = {"PROVIDER_TRANSIENT_ERROR", "PROVIDER_REQUEST_REJECTED", "PROVIDER_CLIENT_ERROR"}
    provider_errors = {"EmbeddingError", "AuthenticationError", "RateLimitError",
                       "APIConnectionError", "APITimeoutError", "InternalServerError"}
    if status in {"failed", "error"}:
        label = "provider" if (error_class in provider_errors or row.get("stage") in {
            "query_embedding", "provider", "model_provider"}
            or error.get("code") in provider_codes
            or any(u.get("error_code") in provider_codes for u in failed_usage)) else "runtime"
        labels.add(label)
        findings.append({"label": label, "basis": "recorded_run_failure", "error_class": error_class,
                         "stage": row.get("stage"), "model_errors": [
                             {"stage": u.get("stage"), "error_code": u.get("error_code")}
                             for u in failed_usage]})
    validation_errors = result.get("validation_errors") or audit.get("validation_errors") or []
    if validation_errors:
        labels.add("validation")
        findings.append({"label": "validation", "basis": "recorded_validation_errors",
                         "errors": validation_errors})
    review = _dict(result.get("coverage_review"))
    if status == "needs_review" or review.get("assessment") in {"partial", "incomplete", "insufficient"}:
        labels.add("review")
        findings.append({"label": "review", "basis": "workflow_requests_review",
                         "assessment": review.get("assessment")})
    if _dict(audit.get("checks")).get("no_execution_before_approval") is False:
        labels.add("execution")
        findings.append({"label": "execution", "basis": "execution_before_approval_check_failed"})
    if row.get("execution_error") or result.get("execution_error"):
        labels.add("execution")
        findings.append({"label": "execution", "basis": "recorded_execution_error"})
    if any(event.get("event", event.get("kind", event.get("type"))) == "node.failed"
           and _dict(event.get("data")).get("node") == "execute" for event in row.get("events") or []):
        labels.add("execution")
        findings.append({"label": "execution", "basis": "recorded_execute_node_failure"})
    human_review = _dict(semantic_review)
    verified_human_review = False
    if human_review:
        from meeting_agent.evaluation_review import output_fingerprint

        verified_human_review = (
            human_review.get("reviewer_type") == human_review.get("source_reviewer_type") == "human"
            and human_review.get("evaluation_id") == row.get("evaluation_id")
            and human_review.get("output_fingerprint") == output_fingerprint(row)
            and human_review.get("overall") in {"full", "partial", "fail"})
    if verified_human_review:
        required_facts = _dict(row.get("expected")).get("required_facts", [])
        missing = [{"fact_index": fact["fact_index"], "fact": required_facts[fact["fact_index"]]}
                   for fact in human_review.get("facts", []) if fact.get("covered") is False
                   and type(fact.get("fact_index")) is int and 0 <= fact["fact_index"] < len(required_facts)]
        if missing and all_evidence("context") is True:
            labels.add("generation_omission")
            findings.append({"label": "generation_omission", "basis": "human_review_missing_facts_with_complete_gold_context",
                             "missing_facts": missing})
    else:
        unknowns.append("semantic_answer_quality_not_human_verified")
    if not spans:
        unknowns.append("no_annotated_source_spans_for_coverage")
    context_chars = sum(c["char_end"] - c["char_start"] for c in evidence) if evidence is not None else None
    return {
        "case_id": row.get("case_id"), "evaluation_id": row.get("evaluation_id"),
        "source_meeting_id": row.get("source_meeting_id", row.get("meeting_id")),
        "group_id": row.get("group_id"), "split": row.get("split", row.get("benchmark_split")),
        "retrieval_mode": row.get("retrieval_mode", diagnostics.get("requested_mode")),
        "actual_retrieval_mode": row.get("actual_retrieval_mode", diagnostics.get("actual_mode")),
        "fallback": row.get("fallback", diagnostics.get("fallback")), "status": status,
        "expected_type": expected_type, "answerable": answerable,
        "labels": sorted(labels), "findings": findings, "unknowns": sorted(set(unknowns)),
        "evidence": {"gold_span_count": len(spans),
                     "coverage_scope": "answer_evidence" if answerable else "background_context",
                     "candidate_all_evidence": all_evidence("candidate"),
                     "context_all_evidence": all_evidence("context"),
                     **{f"{stage}_span_recall": mean(s[stage]["complete"] for s in spans)
                        if spans and all(s[stage]["complete"] is not None for s in spans) else None
                        for stage in ("candidate", "context")}, "spans": spans},
        "packing": {"context_chars": context_chars, "max_context_chars": max_context_chars,
                    "remaining_chars": max_context_chars - context_chars
                    if max_context_chars is not None and context_chars is not None else None,
                    "context_window_count": len(evidence) if evidence is not None else None,
                    "top_k": top_k, "temporal_intent": diagnostics.get("temporal_intent"),
                    "causal_neighbor_displacement": "unknown_without_verified_counterfactual"},
    }


def _replay_packer(
    chunks: list[Chunk], candidates: list[dict], question: str, *, max_chars: int,
    top_k: int, include_neighbors: bool = True,
) -> tuple[list[Chunk], list[dict]]:
    """Instrument shared-whole-context-v1; caller verifies baseline reproduction.

    Inputs contain no gold. Disabling neighbors is an offline dev ablation,
    preserving the temporal anchor and all candidate ranks.
    """
    by_id = {c.chunk_id: c for c in chunks}
    ordered = sorted(chunks, key=lambda c: (c.char_start, c.ordinal))
    priority: list[Chunk] = []
    reasons: dict[str, list[str]] = {}

    def add(chunk: Chunk, reason: str) -> None:
        if chunk.chunk_id not in reasons:
            priority.append(chunk)
            reasons[chunk.chunk_id] = []
        reasons[chunk.chunk_id].append(reason)

    if _TEMPORAL_QUESTION.search(question) and candidates:
        anchor = max((by_id[r["chunk_id"]] for r in candidates[:top_k]), key=lambda c: c.char_start)
        add(anchor, "latest_relevant")
        position = ordered.index(anchor)
        neighbors = [i for i in (position - 1, position + 1) if 0 <= i < len(ordered)]
        if len(neighbors) < 2:
            neighbors += [i for i in (position - 2, position + 2)
                          if 0 <= i < len(ordered)][:2 - len(neighbors)]
        for i in sorted(neighbors) if include_neighbors else []:
            low, high = sorted((i, position))
            if all(ordered[j].char_end == ordered[j + 1].char_start for j in range(low, high)):
                add(ordered[i], "temporal_neighbor")
    for row in candidates:
        add(by_id[row["chunk_id"]], "candidate_rank")
    selected, windows, decisions = [], [], []
    remaining = max_chars
    window_cap = min(max_chars, max(1800, max_chars // 2))
    ranks = {row["chunk_id"]: index for index, row in enumerate(candidates, start=1)}
    for index, chunk in enumerate(priority, start=1):
        proposal = _coalesce_context([*selected, chunk], window_cap)
        rejection = ("character_budget" if len(chunk.text) > remaining else
                     "empty_chunk" if not chunk.text.strip() else
                     "window_count" if len(proposal) > top_k else None)
        decisions.append({"chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
                          "char_start": chunk.char_start, "char_end": chunk.char_end,
                          "chunk_chars": len(chunk.text), "priority": index,
                          "candidate_rank": ranks.get(chunk.chunk_id), "reasons": reasons[chunk.chunk_id],
                          "remaining_chars_before": remaining, "proposed_window_count": len(proposal),
                          "accepted": rejection is None, "rejection": rejection})
        if rejection is None:
            selected.append(chunk)
            windows = proposal
            remaining -= len(chunk.text)
    # Source-window fallback is uncommon and is deliberately not diagnosed by
    # the mirrored replay. A non-reproduced baseline is marked unknown below.
    return [window for window, _ in windows], decisions


def _signature(chunks: list[Chunk] | list[dict]) -> list[tuple[int, int]]:
    return sorted((_chunk_dict(c)["char_start"], _chunk_dict(c)["char_end"]) for c in chunks)


def _packing_replay(row: dict, case: dict, chunks: list[Chunk], diagnosis: dict,
                    *, max_chars: int, top_k: int, run_dev_ablations: bool) -> None:
    diagnostics = _retrieval_diagnostics(row)
    ranks = diagnostics.get("candidate_ranks")
    known_ids = {c.chunk_id for c in chunks}
    if (diagnostics.get("packer_version") != "shared-whole-context-v1"
            or not isinstance(ranks, list) or any(r.get("chunk_id") not in known_ids for r in ranks)):
        diagnosis["packing"]["replay_status"] = "unavailable_or_unsupported_packer"
        return
    expected_context = row.get("evidence", _dict(row.get("result")).get("evidence"))
    if not isinstance(expected_context, list):
        diagnosis["packing"]["replay_status"] = "context_unavailable"
        return
    replayed, decisions = _replay_packer(chunks, ranks, case["question"], max_chars=max_chars, top_k=top_k)
    production, _ = pack_context(chunks, ranks, case["question"], max_chars=max_chars, top_k=top_k)
    if _signature(replayed) != _signature(expected_context) or _signature(production) != _signature(replayed):
        diagnosis["packing"]["replay_status"] = "baseline_did_not_reproduce"
        return
    packing = diagnosis["packing"]
    packing["replay_status"] = "verified_against_report_and_current_packer"
    packing["decisions"] = decisions
    neighbors = [d for d in decisions if d["accepted"] and "temporal_neighbor" in d["reasons"]]
    packing["selected_temporal_neighbor_chars"] = sum(d["chunk_chars"] for d in neighbors)
    packing["selected_non_candidate_neighbor_chars"] = sum(
        d["chunk_chars"] for d in neighbors if d["candidate_rank"] is None)
    lost = [s for s in diagnosis["evidence"]["spans"]
            if s["candidate"]["complete"] is True and s["context"]["complete"] is False]
    for span in lost:
        supporting = set(span["candidate"]["supporting_chunk_ids"])
        span["packing_decisions"] = [d for d in decisions if d["chunk_id"] in supporting]
    if not run_dev_ablations or diagnosis["split"] != "dev":
        packing["ablation_status"] = "not_run_test_or_disabled"
        return
    ablations = []
    # Fixed generic ablations, never gold-aware packing or test-split tuning.
    for name, budget, neighbors_enabled in (
        ("disable_temporal_neighbors_keep_anchor", max_chars, False),
        ("increase_budget_50_percent", max_chars * 3 // 2, True),
    ):
        context, _ = _replay_packer(chunks, ranks, case["question"], max_chars=budget,
                                    top_k=top_k, include_neighbors=neighbors_enabled)
        coverages = {s["span_id"]: _coverage(s["char_start"], s["char_end"],
                                            [c.model_dump() for c in context])["complete"]
                     for s in diagnosis["evidence"]["spans"] if not s["resolution_error"]}
        recovered = [s["span_id"] for s in lost if coverages.get(s["span_id"])]
        newly_lost = [s["span_id"] for s in diagnosis["evidence"]["spans"]
                      if s["context"]["complete"] is True and coverages.get(s["span_id"]) is False]
        ablations.append({"name": name, "split": "dev", "max_context_chars": budget,
                          "context_chars": sum(len(c.text) for c in context),
                          "context_all_evidence": all(coverages.values()) if coverages else None,
                          "recovered_lost_span_ids": recovered, "newly_lost_span_ids": newly_lost})
        if name == "disable_temporal_neighbors_keep_anchor":
            packing["causal_neighbor_displacement"] = bool(recovered)
            packing["neighbor_displacement_scope"] = "fixed_candidate_dev_counterfactual_only"
    packing["dev_ablations"] = ablations


def analyze_report(report: dict, dataset: dict | None = None, *, include_quotes: bool = False,
                   run_dev_ablations: bool = True, annotations: list[dict] | None = None) -> dict:
    """Analyze historical hybrid reports or v2 end-to-end reports, without a model."""
    dataset = dataset or {}
    cases = {c["case_id"]: c for c in dataset.get("cases", [])}
    meetings = {m["meeting_id"]: m for m in dataset.get("meetings", [])}
    builds = {b["source_meeting_id"]: b for b in report.get("builds", [])}
    protocol = _dict(report.get("protocol"))
    budget = protocol.get("max_context_chars", _dict(report.get("configuration")).get("max_context_chars"))
    top_k = protocol.get("top_k", 6)
    verified = {}
    if annotations:
        from meeting_agent.evaluation_review import _verified_annotations

        verified = _verified_annotations(report, annotations)
    output = []
    for original in report.get("rows", report.get("cases", [])):
        case = cases.get(original["case_id"], original)
        source_id = original.get("source_meeting_id", case.get("meeting_id"))
        meeting = meetings.get(source_id, {})
        transcript = meeting.get("transcript")
        source_problem = None
        if transcript is not None:
            digest = hashlib.sha256(transcript.encode()).hexdigest()
            declared_digests = [container["transcript_sha256"]
                                for container in (meeting, _dict(meeting.get("source")))
                                if "transcript_sha256" in container]
            if any(declared != digest for declared in declared_digests):
                source_problem, transcript = "dataset_transcript_sha256_mismatch", None
            elif builds.get(source_id, {}).get("source_sha256", digest) != digest:
                source_problem, transcript = "report_source_sha256_mismatch", None
        runtime_id = original.get("runtime_meeting_id") or builds.get(source_id, {}).get("runtime_meeting_id")
        result_evidence = _dict(original.get("result")).get("evidence") or []
        if not runtime_id and result_evidence:
            runtime_id = result_evidence[0].get("meeting_id")
        chunks = chunk_transcript(runtime_id, transcript) if runtime_id and transcript is not None else None
        arms = original.get("arms")
        rows = [original | arm | {"retrieval_mode": mode} for mode, arm in arms.items()] if arms else [original]
        for row in rows:
            row = {**row, "source_meeting_id": source_id,
                   "expected": case.get("expected", row.get("expected", {})),
                   "split": row.get("split", row.get("benchmark_split", case.get("split", case.get("benchmark_split"))))}
            if source_problem:
                # Offsets from a different transcript version must not become
                # apparent misses or successes against this fixture.
                row = {**row, "evidence": None,
                       "result": {**_dict(row.get("result")), "evidence": None}}
            annotation = verified.get((row.get("evaluation_id"), "human"))
            annotation = {**annotation, "source_reviewer_type": "human"} if annotation else None
            diagnosis = diagnose_case(row, transcript=transcript, chunks=chunks,
                                      max_context_chars=budget, top_k=top_k, include_quotes=include_quotes,
                                      semantic_review=annotation)
            if source_problem:
                diagnosis["unknowns"].append(source_problem)
            if chunks is not None and "question" in case and budget:
                _packing_replay(row, case, chunks, diagnosis, max_chars=budget, top_k=top_k,
                                run_dev_ablations=run_dev_ablations)
            output.append(diagnosis)
    modes = sorted({r["retrieval_mode"] or "unknown" for r in output})
    summary = {}
    for mode in modes:
        selected = [r for r in output if (r["retrieval_mode"] or "unknown") == mode]
        annotated = [r for r in selected if r["evidence"]["gold_span_count"]]
        positive = [r for r in annotated if r["answerable"]]
        known = [r for r in positive if r["evidence"]["candidate_all_evidence"] is not None
                 and r["evidence"]["context_all_evidence"] is not None]
        summary[mode] = {
            "row_count": len(selected), "answerable_count": sum(r["answerable"] for r in selected),
            "annotated_span_case_count": len(annotated), "annotated_answerable_count": len(positive),
            "known_candidate_and_context_count": len(known),
            "candidate_all_evidence_count": sum(r["evidence"]["candidate_all_evidence"] is True for r in positive),
            "context_all_evidence_count": sum(r["evidence"]["context_all_evidence"] is True for r in positive),
            "candidate_complete_context_incomplete_case_ids": [r["case_id"] for r in known
                if r["evidence"]["candidate_all_evidence"] and not r["evidence"]["context_all_evidence"]],
            "context_rescued_candidate_incomplete_case_ids": [r["case_id"] for r in known
                if not r["evidence"]["candidate_all_evidence"] and r["evidence"]["context_all_evidence"]],
            "labels": dict(Counter(label for r in selected for label in r["labels"])),
            "verified_packer_replay_count": sum(r["packing"].get("replay_status") ==
                "verified_against_report_and_current_packer" for r in selected),
            "by_expected_type": {
                expected_type: {
                    "row_count": sum(r["expected_type"] == expected_type for r in selected),
                    "annotated_span_case_count": sum(r["expected_type"] == expected_type for r in annotated),
                    "coverage_scope": "answer_evidence" if expected_type in {"answer", "actions"} else "background_context",
                    "candidate_annotated_spans_complete_count": sum(
                        r["expected_type"] == expected_type and r["evidence"]["candidate_all_evidence"] is True
                        for r in annotated),
                    "context_annotated_spans_complete_count": sum(
                        r["expected_type"] == expected_type and r["evidence"]["context_all_evidence"] is True
                        for r in annotated),
                } for expected_type in sorted({r["expected_type"] for r in selected if r["expected_type"] is not None})},
        }
    return {"diagnostics_version": DIAGNOSTICS_VERSION, "source_protocol_version": report.get("protocol_version"),
            "summary": summary, "rows": output,
            "limitations": [
                "Gold coverage is annotation-relative source coverage, not semantic answer accuracy.",
                "Answerable evidence totals include answer/actions only; abstain/clarify spans describe background context.",
                "Missing candidate telemetry, source mismatch, and absent human review remain unknown.",
                "A recorded review failure is not automatically a confirmed generation error.",
                "Packing replay must reproduce the report before budget attribution is published.",
                "Generic ablations run only on dev; test rows receive diagnosis but no counterfactual tuning.",
                "Already inspected historical test cases should become regression data; obtain a new blind holdout.",
                "No retrieval ranking or production packing strategy is modified; gold is used only for scoring.",
            ]}
