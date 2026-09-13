"""Regression checks for question-preserving lexical retrieval and source windows.

The optional public-fixture check is an exposed development regression, not a
held-out quality estimate. Expected quotes are used only after retrieval returns.
"""

import json
from pathlib import Path

import pytest

from meeting_agent.retrieval import chunk_transcript, retrieve, retrieve_for_question


def assert_source_spans(selected, transcript, diagnostics):
    assert diagnostics["context_chars"] == sum(len(chunk.text) for chunk in selected)
    assert diagnostics["context_chars"] <= diagnostics["max_chars"]
    assert len(selected) <= diagnostics["top_k"]
    assert [chunk.char_start for chunk in selected] == sorted(chunk.char_start for chunk in selected)
    for chunk in selected:
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
        assert chunk.line_start == transcript[:chunk.char_start].count("\n") + 1
        assert chunk.line_end == chunk.line_start + len(chunk.text.splitlines()) - 1


def test_original_question_has_a_reserved_route_despite_irrelevant_rewrites():
    transcript = "A: alpha rollout owner is Alice.\nB: unrelated chatter.\nC: beta gamma delta pricing.\n"
    chunks = chunk_transcript("m", transcript, max_chars=35)
    selected, diagnostics = retrieve_for_question(
        chunks, "alpha rollout owner", ["beta", "gamma", "delta"], top_k=1, max_chars=40,
    )
    assert "Alice" in selected[0].text
    assert diagnostics["query_sources"][0]["source"] == "original"
    assert sum(source["rrf_weight"] for source in diagnostics["query_sources"][1:]) == 1
    assert_source_spans(selected, transcript, diagnostics)


def test_repeated_or_case_changed_queries_cannot_multiply_votes():
    transcript = "A: alpha release.\nB: beta contract.\nC: gamma budget.\n"
    chunks = chunk_transcript("m", transcript, max_chars=20)
    once, first = retrieve_for_question(chunks, "alpha", ["beta", "gamma"])
    repeated, second = retrieve_for_question(chunks, "alpha", ["beta", "BETA", "gamma", "alpha"])
    assert once == repeated
    assert first == second


def test_final_question_keeps_late_revision_and_following_utterance():
    transcript = (
        "A: Release deployment deployment deployment stays on Friday.\n"
        + "B: The catering menu has been discussed.\n" * 20
        + "A: Final deployment decision follows.\n"
        + "B: Cancel Friday; move to Monday instead.\n"
    )
    chunks = chunk_transcript("m", transcript, max_chars=62)
    selected, diagnostics = retrieve_for_question(
        chunks, "What is the final deployment decision?", ["release Friday"],
        top_k=3, max_chars=240,
    )
    assert any("Cancel Friday; move to Monday instead." in chunk.text for chunk in selected)
    assert diagnostics["temporal_intent"]
    assert any("adjacent_temporal_context" in entry["reasons"] for entry in diagnostics["selected"])
    assert_source_spans(selected, transcript, diagnostics)


def test_temporal_queries_do_not_blindly_return_unrelated_tail():
    transcript = "A: catering menu.\nB: chairs tables.\nC: thank you goodbye.\n"
    chunks = chunk_transcript("m", transcript, max_chars=22)
    selected, diagnostics = retrieve_for_question(chunks, "What is the final quantum entanglement result?", [])
    assert selected == []
    assert diagnostics["source_chunk_count"] == 0
    assert diagnostics["context_chars"] == 0


def test_closing_anchor_retains_two_preceding_chunks_before_distracting_plan_leaders():
    transcript = (
        "A: Deployment decision development branch proposal is Friday.\n"
        + "B: Cost pricing budget contract audit.\n" * 12
        + "A: Deadline is next Tuesday after review.\n"
        + "B: This condition applies to the release.\n"
        + "A: Final deployment decision: proceed.\n"
    )
    chunks = chunk_transcript("m", transcript, max_chars=62)
    selected, diagnostics = retrieve_for_question(
        chunks, "What is the final deployment decision?", ["cost pricing", "budget contract", "audit"],
        max_chars=190,
    )
    assert any("Deadline is next Tuesday after review." in chunk.text for chunk in selected)
    assert any("This condition applies to the release." in chunk.text for chunk in selected)
    assert any("Final deployment decision: proceed." in chunk.text for chunk in selected)
    assert_source_spans(selected, transcript, diagnostics)


def test_asr_initialism_aliases_are_generic_and_do_not_rewrite_source():
    transcript = "A: The A_P_I_ is ready.\nB: The U_I_ is pending.\nC: Budget deferred.\n"
    chunks = chunk_transcript("m", transcript, max_chars=26)
    for query, literal in [("api", "A_P_I_"), ("ui", "U_I_")]:
        selected, diagnostics = retrieve_for_question(chunks, query, [])
        assert literal in selected[0].text
        assert_source_spans(selected, transcript, diagnostics)
    # The historical tokenizer/ranker remains unchanged for baseline comparisons.
    assert retrieve(chunks, ["api"]) == []


def test_budget_does_not_append_a_useless_prefix_from_next_chunk():
    transcript = "A: alpha agreed.\nB: beta remains undecided after extensive discussion.\n"
    chunks = chunk_transcript("m", transcript, max_chars=60)
    first_size = len(chunks[0].text)
    selected, diagnostics = retrieve_for_question(chunks, "alpha beta", [], max_chars=first_size + 3)
    assert selected == [chunks[0]]
    assert diagnostics["context_chars"] == first_size
    assert_source_spans(selected, transcript, diagnostics)


def test_oversized_source_uses_matching_window_with_exact_new_id_and_offsets():
    transcript = "A: General introduction.\n" * 20 + "B: Helium valve owner is Alice.\n"
    chunks = chunk_transcript("m", transcript, max_chars=2000)
    selected, diagnostics = retrieve_for_question(chunks, "helium valve owner", [], max_chars=45)
    assert len(selected) == 1
    assert "Helium valve owner is Alice." in selected[0].text
    assert selected[0].chunk_id != chunks[0].chunk_id
    assert diagnostics["selected"][0]["source_chunk_ids"] == [chunks[0].chunk_id]
    assert_source_spans(selected, transcript, diagnostics)
    assert retrieve_for_question(chunks, "helium valve owner", [], max_chars=45)[0] == selected
    assert "".join(chunk.text for chunk in chunks) == transcript


@pytest.mark.parametrize("separator", ["\r", "\r\n", "\u2028", "\x85"])
def test_source_window_line_offsets_follow_python_splitlines(separator):
    transcript = ("A: General introduction." + separator) * 20 + "B: Helium valve owner is Alice." + separator
    chunks = chunk_transcript("m", transcript, max_chars=2000)
    selected, diagnostics = retrieve_for_question(chunks, "helium valve owner", [], max_chars=35)
    assert selected[0].text == "B: Helium valve owner is Alice." + separator
    assert selected[0].line_start == 21
    assert selected[0].line_end == 21
    assert selected[0].text == transcript[selected[0].char_start:selected[0].char_end]
    assert diagnostics["context_chars"] <= 35


def test_character_window_start_does_not_split_crlf_and_invent_a_line():
    transcript = "A:\r\n" + "x" * 9 + " helium " + "z" * 100
    selected, diagnostics = retrieve_for_question(chunk_transcript("m", transcript), "helium", [], max_chars=33)
    assert selected[0].char_start == 4
    assert selected[0].line_start == selected[0].line_end == 2
    assert not selected[0].text.startswith("\n")
    assert_source_spans(selected, transcript, diagnostics)


def test_character_window_end_does_not_split_crlf():
    transcript = "x" * 9 + " helium " + "z" * 15 + "\r\n" + "q" * 100
    selected, diagnostics = retrieve_for_question(chunk_transcript("m", transcript), "helium", [], max_chars=33)
    assert selected[0].char_end == 32
    assert selected[0].line_start == selected[0].line_end == 1
    assert not selected[0].text.endswith("\r")
    assert_source_spans(selected, transcript, diagnostics)


def test_externally_supplied_huge_chunk_respects_window_cap():
    transcript = "A: Background content.\n" * 220 + "B: Helium valve owner is Alice.\n"
    chunks = chunk_transcript("m", transcript, max_chars=10_000)
    selected, diagnostics = retrieve_for_question(chunks, "helium valve owner", [], max_chars=4000)
    assert selected and "Helium valve owner is Alice." in selected[0].text
    assert len(selected[0].text) <= diagnostics["max_window_chars"] == 2000
    assert_source_spans(selected, transcript, diagnostics)


def test_contiguous_sources_can_merge_but_noncontiguous_text_cannot():
    transcript = "A: alpha first.\nB: beta second.\nC: noise only.\nD: gamma last.\n"
    chunks = chunk_transcript("m", transcript, max_chars=16)
    selected, diagnostics = retrieve_for_question(chunks, "alpha beta gamma", [], top_k=2, max_chars=100)
    assert len(selected) == 2
    assert diagnostics["source_chunk_count"] == 3
    merged = next(chunk for chunk in selected if "alpha" in chunk.text)
    assert "beta" in merged.text
    assert "gamma" not in merged.text
    assert merged.chunk_id not in {chunk.chunk_id for chunk in chunks}
    assert_source_spans(selected, transcript, diagnostics)
    assert retrieve_for_question(list(reversed(chunks)), "alpha beta gamma", [], top_k=2, max_chars=100)[0] == selected


def test_temporal_plan_route_can_recover_indirect_commitment():
    transcript = (
        "A: Owner will discuss responsibility.\n"
        "B: Some other discussion.\n"
        "A: I will prepare the notes by next session.\n"
        "B: Thanks; session closed.\n"
    )
    chunks = chunk_transcript("m", transcript, max_chars=50)
    selected, diagnostics = retrieve_for_question(
        chunks, "What is the owner commitment at the end?", ["prepare notes", "by next session"],
        top_k=3, max_chars=180,
    )
    assert any("prepare the notes by next session" in chunk.text for chunk in selected)
    assert_source_spans(selected, transcript, diagnostics)


def test_mixed_meetings_fail_closed_even_when_empty_budget():
    chunks = [*chunk_transcript("m1", "A: alpha."), *chunk_transcript("m2", "A: alpha.")]
    with pytest.raises(ValueError, match="single scoped meeting"):
        retrieve_for_question(chunks, "alpha", [])
    with pytest.raises(ValueError, match="single scoped meeting"):
        retrieve_for_question(chunks, "alpha", [], top_k=0)


@pytest.mark.parametrize("budget", [{"top_k": 0}, {"max_chars": 0}])
def test_zero_budget_is_empty_and_diagnostic(budget):
    selected, diagnostics = retrieve_for_question(chunk_transcript("m", "A: alpha."), "alpha", [], **budget)
    assert selected == []
    assert diagnostics["context_chars"] == 0


@pytest.mark.parametrize("budget", [{"top_k": -1}, {"max_chars": -1}])
def test_negative_budget_is_rejected(budget):
    with pytest.raises(ValueError, match="cannot be negative"):
        retrieve_for_question([], "alpha", [], **budget)


@pytest.mark.parametrize("planning_source", ["original", "previous_model", "first_fix"])
def test_exposed_public_development_regression_retains_final_and_followup_evidence(planning_source):
    fixture_dir = Path(__file__).resolve().parents[1] / "data/local/meeting-corpus/evaluation"
    dataset_path = fixture_dir / "public-meeting-checks-v1.json"
    report_path = fixture_dir / ({
        "original": "flash-public-20260910T150231Z.json",
        "previous_model": "flash-public-20260910T150231Z.json",
        "first_fix": "longfix-public-20260910T154152Z.json",
    }[planning_source])
    if not dataset_path.exists() or not report_path.exists():
        pytest.skip("Optional public development fixtures are not distributed with the repository")
    dataset = json.loads(dataset_path.read_text())
    report = json.loads(report_path.read_text())
    # Known failures are deliberately exposed development regressions. Neither
    # the case identifier nor expected answer/quotes is an input to retrieval.
    regression_ids = {"ami_es2014a_final_scope", "ami_es2014a_pm_followup"}
    for case in dataset["cases"]:
        if case["case_id"] not in regression_ids:
            continue
        meeting = next(m for m in dataset["meetings"] if m["meeting_id"] == case["meeting_id"])
        assert meeting["visibility"] == "public"
        previous = next(r for r in report["cases"] if r["case_id"] == case["case_id"])
        planned_queries = [] if planning_source == "original" else previous["result"]["plan"]["queries"]
        selected, diagnostics = retrieve_for_question(
            chunk_transcript(meeting["meeting_id"], meeting["transcript"]), case["question"],
            planned_queries, max_chars=6000,
        )
        assert all(any(quote in chunk.text for chunk in selected) for quote in case["expected"]["gold_quotes"])
        assert_source_spans(selected, meeting["transcript"], diagnostics)
