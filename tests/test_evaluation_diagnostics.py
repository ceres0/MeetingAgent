import hashlib
from copy import deepcopy

import pytest

from meeting_agent.evaluation_diagnostics import analyze_report, diagnose_case
from meeting_agent.hybrid_retrieval import pack_context
from meeting_agent.retrieval import chunk_transcript


def source_chunk(identifier, start, end, transcript, meeting_id="runtime-meeting"):
    return {"chunk_id": identifier, "meeting_id": meeting_id, "char_start": start,
            "char_end": end, "text": transcript[start:end]}


def row_with_sources(transcript="abcdefghij"):
    chunks = [source_chunk("a", 0, 5, transcript), source_chunk("b", 5, 10, transcript)]
    row = {"case_id": "case-1", "evaluation_id": "eval-1", "status": "completed", "retrieval_mode": "hybrid",
           "expected": {"type": "answer", "gold_quotes": ["defg"], "required_facts": ["fact"]},
           "result": {"evidence": chunks, "retrieval_diagnostics": {"candidate_ids": ["a", "b"]}}}
    return row, chunks


def test_quote_across_adjacent_source_chunks_and_context_windows_uses_union():
    row, chunks = row_with_sources()
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    span = result["evidence"]["spans"][0]
    assert span["candidate"]["complete_at_prefix_rank"] == 2
    assert span["context"]["complete"] is True
    assert span["context"]["covered_intervals"] == [[3, 7]]
    assert "quote" not in span
    assert result["evidence"]["candidate_span_recall"] == 1
    assert result["labels"] == []


def test_merged_window_id_does_not_need_to_equal_source_chunk_id():
    row, chunks = row_with_sources()
    row["result"]["evidence"] = [source_chunk("merged-new-id", 0, 10, "abcdefghij")]
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks, include_quotes=True)
    assert result["evidence"]["context_all_evidence"] is True
    assert result["evidence"]["spans"][0]["quote"] == "defg"


def test_gap_between_windows_is_recorded_as_context_loss():
    row, chunks = row_with_sources()
    row["result"]["evidence"] = [source_chunk("left", 0, 5, "abcdefghij"),
                                  source_chunk("right", 6, 10, "abcdefghij")]
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    span = result["evidence"]["spans"][0]
    assert span["context"]["missing_intervals"] == [[5, 6]]
    assert result["labels"] == ["context_loss"]
    assert result["evidence"]["context_span_recall"] == 0


def test_repeated_quote_requires_offsets_instead_of_matching_wrong_occurrence():
    transcript = "same text same"
    chunks = [source_chunk("a", 0, 4, transcript)]
    row = {"expected": {"gold_quotes": ["same"]}, "result": {"evidence": chunks}}
    result = diagnose_case(row, transcript=transcript, chunks=chunks)
    assert result["evidence"]["context_all_evidence"] is None
    assert "ambiguous_quote_requires_explicit_source_offsets" in result["unknowns"]
    row["expected"] = {"gold_spans": [{"char_start": 10, "char_end": 14, "quote": "same"}]}
    result = diagnose_case(row, transcript=transcript, chunks=chunks)
    assert result["evidence"]["context_all_evidence"] is False


def test_missing_candidate_telemetry_does_not_become_retrieval_failure():
    row, chunks = row_with_sources()
    row["result"].pop("retrieval_diagnostics")
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert result["evidence"]["candidate_all_evidence"] is None
    assert result["evidence"]["context_all_evidence"] is True
    assert "retrieval_missing" not in result["labels"]


def test_empty_recorded_candidates_are_a_known_miss():
    row, chunks = row_with_sources()
    row["result"]["retrieval_diagnostics"]["candidate_ids"] = []
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert result["evidence"]["candidate_all_evidence"] is False
    assert result["labels"] == ["retrieval_missing"]


@pytest.mark.parametrize("mutation", ["text", "bounds", "meeting", "hash"])
def test_invalid_context_provenance_stays_unknown(mutation):
    row, chunks = row_with_sources()
    row["result"]["evidence"] = [dict(chunks[0]), dict(chunks[1])]
    first = row["result"]["evidence"][0]
    if mutation == "text":
        first["text"] = "FAKED"
    elif mutation == "bounds":
        first["char_end"] = 11
    elif mutation == "meeting":
        first["meeting_id"] = "different-meeting"
    else:
        first["text_sha256"] = "bad-hash"
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert result["evidence"]["context_all_evidence"] is None
    assert "context_loss" not in result["labels"]


def test_quote_without_transcript_and_invalid_gold_stay_unknown():
    row, chunks = row_with_sources()
    result = diagnose_case(row, chunks=chunks)
    assert result["evidence"]["context_all_evidence"] is None
    assert "source_text_unavailable_for_quote_offsets" in result["unknowns"]
    row["expected"]["gold_spans"] = [{"char_start": 0, "char_end": 4, "quote": "defg"}]
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert result["evidence"]["context_all_evidence"] is None
    assert "gold_span_source_mismatch" in result["unknowns"]


def test_keyword_failure_and_model_review_do_not_prove_generation_omission():
    row, chunks = row_with_sources()
    row["audit"] = {"checks": {"text_group_0": False}}
    row["result"]["coverage_review"] = {"assessment": "partial", "missing_aspects": ["fact"]}
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert "review" in result["labels"]
    assert "generation_omission" not in result["labels"]
    from meeting_agent.evaluation_review import output_fingerprint

    review = {"reviewer_type": "human", "source_reviewer_type": "human", "overall": "partial",
              "facts": [{"fact_index": 0, "covered": False}], "evaluation_id": "eval-1",
              "output_fingerprint": output_fingerprint(row)}
    assert "generation_omission" in diagnose_case(row, transcript="abcdefghij", chunks=chunks,
                                                   semantic_review=review)["labels"]
    row["result"]["evidence"] = []
    review["output_fingerprint"] = output_fingerprint(row)
    assert "generation_omission" not in diagnose_case(row, transcript="abcdefghij", chunks=chunks,
                                                       semantic_review=review)["labels"]


def test_stale_or_agent_annotation_does_not_become_human_generation_diagnosis():
    from meeting_agent.evaluation_review import output_fingerprint

    row, chunks = row_with_sources()
    review = {"reviewer_type": "human", "source_reviewer_type": "agent", "overall": "partial",
              "facts": [{"fact_index": 0, "covered": False}], "evaluation_id": "eval-1",
              "output_fingerprint": output_fingerprint(row)}
    assert "generation_omission" not in diagnose_case(row, transcript="abcdefghij", chunks=chunks,
                                                       semantic_review=review)["labels"]
    review.update({"source_reviewer_type": "human", "output_fingerprint": "stale"})
    assert "generation_omission" not in diagnose_case(row, transcript="abcdefghij", chunks=chunks,
                                                       semantic_review=review)["labels"]


@pytest.mark.parametrize(("error_class", "expected_label"), [
    ("RateLimitError", "provider"), ("RuntimeError", "runtime"), (None, "runtime"),
])
def test_explicit_provider_failure_is_separate_from_unattributed_runtime(error_class, expected_label):
    result = diagnose_case({"status": "failed", "error_class": error_class})
    assert result["labels"] == [expected_label]
    assert "semantic_answer_quality_not_human_verified" in result["unknowns"]


def test_validation_execution_and_review_are_recorded_independently():
    row, chunks = row_with_sources()
    row["status"] = "needs_review"
    row["result"]["validation_errors"] = ["invalid.owner"]
    row["audit"] = {"checks": {"no_execution_before_approval": False}}
    result = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert result["labels"] == ["execution", "review", "validation"]


@pytest.mark.parametrize("event_key", ["event", "kind", "type"])
def test_retrieval_diagnostics_can_be_recovered_from_trace_event(event_key):
    row, chunks = row_with_sources()
    diagnostics = row["result"].pop("retrieval_diagnostics")
    row["events"] = [{event_key: "retrieval.selected", "data": diagnostics}]
    assert diagnose_case(row, transcript="abcdefghij", chunks=chunks)["evidence"]["candidate_all_evidence"]


def test_sanitized_provider_trace_and_execution_failure_are_understood():
    row = {"status": "failed", "error": {"code": "NODE_EXECUTION_FAILED"}, "events": [
        {"event": "model.usage", "data": {"outcome": "failed", "stage": "draft",
                                            "error_code": "PROVIDER_TRANSIENT_ERROR"}}]}
    assert diagnose_case(row)["labels"] == ["provider"]
    row["events"] = [{"event": "node.failed", "data": {"node": "execute"}}]
    assert diagnose_case(row)["labels"] == ["execution", "runtime"]


def fixture_report(split="dev"):
    transcript = "A" * 880 + "\n" + "B" * 880 + "\n" + "C" * 880 + "\n"
    digest = hashlib.sha256(transcript.encode()).hexdigest()
    chunks = chunk_transcript("runtime-id", transcript)
    ranks = [{"chunk_id": chunks[i].chunk_id, "rank": rank} for rank, i in enumerate((0, 2, 1), start=1)]
    evidence, diagnostics = pack_context(chunks, ranks, "What was decided?", max_chars=1800, top_k=2)
    diagnostics.update({"candidate_ranks": ranks, "candidate_ids": [r["chunk_id"] for r in ranks]})
    case = {"case_id": "case-1", "meeting_id": "source-id", "benchmark_split": split,
            "question": "What was decided?", "expected": {"type": "answer", "gold_spans": [
                {"char_start": 900, "char_end": 904, "quote": transcript[900:904]}]}}
    dataset = {"meetings": [{"meeting_id": "source-id", "transcript": transcript, "transcript_sha256": digest}],
               "cases": [case]}
    report = {"protocol_version": "source-span-controlled-retrieval-v1",
              "protocol": {"max_context_chars": 1800, "top_k": 2},
              "builds": [{"source_meeting_id": "source-id", "runtime_meeting_id": "runtime-id", "source_sha256": digest}],
              "cases": [{"case_id": "case-1", "source_meeting_id": "source-id", "benchmark_split": split,
                         "arms": {"hybrid": {"status": "ok", "evidence": [c.model_dump() for c in evidence],
                                              "diagnostics": diagnostics}}}]}
    return report, dataset


def test_historical_report_rebuilds_runtime_chunk_ids_and_attributes_budget():
    report, dataset = fixture_report()
    result = analyze_report(report, dataset)
    diagnosis = result["rows"][0]
    assert result["summary"]["hybrid"]["candidate_complete_context_incomplete_case_ids"] == ["case-1"]
    assert diagnosis["packing"]["replay_status"] == "verified_against_report_and_current_packer"
    decisions = diagnosis["evidence"]["spans"][0]["packing_decisions"]
    assert decisions[0]["candidate_rank"] == 3
    assert decisions[0]["rejection"] == "character_budget"
    assert decisions[0]["remaining_chars_before"] == 38
    budget_ablation = diagnosis["packing"]["dev_ablations"][1]
    assert budget_ablation["recovered_lost_span_ids"] == [1]


def test_diagnostic_test_split_has_no_counterfactual_experiments():
    report, dataset = fixture_report("test")
    diagnosis = analyze_report(report, dataset)["rows"][0]
    assert diagnosis["packing"]["ablation_status"] == "not_run_test_or_disabled"
    assert "dev_ablations" not in diagnosis["packing"]


def test_packer_replay_never_uses_gold_to_change_rank_or_selection():
    report, dataset = fixture_report()
    first = analyze_report(report, dataset)["rows"][0]
    dataset["cases"][0]["expected"]["gold_spans"] = [{"char_start": 1, "char_end": 3, "quote": "AA"}]
    second = analyze_report(report, dataset)["rows"][0]
    assert first["packing"]["decisions"] == second["packing"]["decisions"]
    assert first["evidence"]["context_all_evidence"] is False
    assert second["evidence"]["context_all_evidence"] is True


def test_nonreproducible_report_does_not_claim_budget_causality():
    report, dataset = fixture_report()
    report["cases"][0]["arms"]["hybrid"]["evidence"] = []
    packing = analyze_report(report, dataset)["rows"][0]["packing"]
    assert packing["replay_status"] == "baseline_did_not_reproduce"
    assert "decisions" not in packing


def test_source_version_mismatch_does_not_score_against_wrong_transcript():
    report, dataset = fixture_report()
    report["builds"][0]["source_sha256"] = "wrong"
    diagnosis = analyze_report(report, dataset)["rows"][0]
    assert "report_source_sha256_mismatch" in diagnosis["unknowns"]
    assert diagnosis["evidence"]["context_all_evidence"] is None
    assert diagnosis["evidence"]["candidate_all_evidence"] is None


@pytest.mark.parametrize("keep_top_level", [False, True])
def test_nested_source_transcript_hash_is_checked_even_with_valid_top_level_hash(keep_top_level):
    report, dataset = fixture_report()
    meeting = dataset["meetings"][0]
    meeting["source"] = {"transcript_sha256": "wrong"}
    if not keep_top_level:
        meeting.pop("transcript_sha256")
    diagnosis = analyze_report(report, dataset)["rows"][0]
    assert "dataset_transcript_sha256_mismatch" in diagnosis["unknowns"]
    assert diagnosis["evidence"]["context_all_evidence"] is None
    assert diagnosis["evidence"]["candidate_all_evidence"] is None


@pytest.mark.parametrize("include_quote", [False, True])
def test_explicit_gold_span_hash_must_match_authoritative_source(include_quote):
    row, chunks = row_with_sources()
    gold = {"char_start": 3, "char_end": 7, "quote_sha256": "wrong"}
    if include_quote:
        gold["quote"] = "defg"
    row["expected"]["gold_spans"] = [gold]
    diagnosis = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert "gold_span_sha256_mismatch" in diagnosis["unknowns"]
    assert diagnosis["evidence"]["spans"][0]["source_verified"] is False
    assert diagnosis["evidence"]["context_all_evidence"] is None
    gold["quote_sha256"] = hashlib.sha256(b"defg").hexdigest()
    diagnosis = diagnose_case(row, transcript="abcdefghij", chunks=chunks)
    assert diagnosis["evidence"]["spans"][0]["source_verified"] is True
    assert diagnosis["evidence"]["context_all_evidence"] is True


def test_abstain_and_clarify_background_spans_are_excluded_from_answerable_totals():
    report, dataset = fixture_report()
    original_case, original_row = dataset["cases"][0], report["cases"][0]
    dataset["cases"], report["cases"] = [], []
    for expected_type in ("answer", "actions", "abstain", "clarify"):
        case, row = deepcopy(original_case), deepcopy(original_row)
        case["case_id"] = row["case_id"] = expected_type
        case["expected"]["type"] = expected_type
        # Choose a covered span so incorrect denominator inclusion would also
        # inflate candidate/context successes, not just the row count.
        case["expected"]["gold_spans"] = [{"char_start": 1, "char_end": 3, "quote": "AA"}]
        dataset["cases"].append(case)
        report["cases"].append(row)
    result = analyze_report(report, dataset)
    summary = result["summary"]["hybrid"]
    assert summary["annotated_span_case_count"] == 4
    assert summary["answerable_count"] == summary["annotated_answerable_count"] == 2
    assert summary["candidate_all_evidence_count"] == summary["context_all_evidence_count"] == 2
    assert summary["known_candidate_and_context_count"] == 2
    for expected_type in ("abstain", "clarify"):
        assert summary["by_expected_type"][expected_type]["row_count"] == 1
        assert summary["by_expected_type"][expected_type]["coverage_scope"] == "background_context"
        row = next(r for r in result["rows"] if r["expected_type"] == expected_type)
        assert row["answerable"] is False
        assert row["evidence"]["coverage_scope"] == "background_context"


def test_v2_end_to_end_rows_resolve_runtime_id_from_evidence():
    report, dataset = fixture_report()
    arm = report["cases"][0]["arms"]["hybrid"]
    report["rows"] = [{"evaluation_id": "eval-1", "case_id": "case-1", "source_meeting_id": "source-id",
                       "retrieval_mode": "hybrid", "split": "dev", "status": "completed",
                       "result": {"evidence": arm["evidence"], "retrieval_diagnostics": arm["diagnostics"]}}]
    report.pop("cases")
    report.pop("builds")
    diagnosis = analyze_report(report, dataset)["rows"][0]
    assert diagnosis["evaluation_id"] == "eval-1"
    assert diagnosis["evidence"]["candidate_all_evidence"] is True
    assert diagnosis["labels"] == ["context_loss"]
