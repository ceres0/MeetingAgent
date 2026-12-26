"""Citation IDs cannot change source text or expand the retrieval scope."""

import json
from copy import deepcopy

import pytest

from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.retrieval import chunk_transcript, retrieve
from meeting_agent.schemas import Draft


def evidence(text, *, meeting_id="m1", chunk_id="c1", char_start=0, line_start=1):
    return {"meeting_id": meeting_id, "chunk_id": chunk_id, "text": text,
            "char_start": char_start, "char_end": char_start + len(text),
            "line_start": line_start, "line_end": line_start + max(len(text.splitlines()), 1) - 1}


def model_draft(*ids, group="answer"):
    item = {"text": "A grounded claim"} if group == "answer" else {"title": "A task"}
    return {group: [{**item, "evidence_ids": list(ids)}], "uncertainties": [],
            "insufficient_evidence": False}


def test_builder_preserves_timestamps_repetitions_crlf_and_source_coordinates():
    original = "[00:01.20] A: We, we said forty.\r\n[00:04.50] B: No, forty euros.\r\n"
    chunk = evidence(original, char_start=102, line_start=7)
    units = build_evidence_units([chunk], max_unit_chars=40)
    assert [unit["quote"] for unit in units] == original.splitlines(keepends=True)
    assert [(unit["line_start"], unit["line_end"]) for unit in units] == [(7, 7), (8, 8)]
    for unit in units:
        assert original[unit["char_start"] - 102:unit["char_end"] - 102] == unit["quote"]
        assert "\r\n" in unit["quote"]


def test_stable_ids_bind_scope_original_text_offsets_and_survive_input_order():
    first, second = evidence("A: actual source.\n"), evidence("B: next source.\n", chunk_id="c2", char_start=18, line_start=2)
    units = build_evidence_units([first, second])
    assert build_evidence_units([first, second]) == units
    assert build_evidence_units([second, first]) == units[::-1]
    for changed in (evidence(first["text"], meeting_id="foreign"),
                    evidence(first["text"], chunk_id="foreign"),
                    evidence(first["text"], char_start=1),
                    evidence("A: Actual source.\n")):
        assert build_evidence_units([changed])[0]["unit_id"] != units[0]["unit_id"]


def test_whole_short_lines_are_packed_once_without_context_expansion():
    text = "A: First turn.\nB: Second turn.\nC: Third turn.\n"
    units = build_evidence_units([evidence(text)], max_unit_chars=32)
    assert units[0]["quote"] == "A: First turn.\nB: Second turn.\n"
    assert (units[0]["line_start"], units[0]["line_end"]) == (1, 2)
    assert "".join(unit["quote"] for unit in units) == text
    assert sum(len(unit["quote"]) for unit in units) == len(text)


def test_long_turn_prefers_sentence_boundary_and_never_invents_speaker_prefix():
    text = "[00:01] A: " + "word " * 80 + ". " + "continuation " * 70 + "\r\n"
    units = build_evidence_units([evidence(text)])
    assert len(units) >= 2
    assert units[0]["quote"].endswith(". ")
    assert "".join(unit["quote"] for unit in units) == text
    assert all(len(unit["quote"]) <= 800 for unit in units)
    assert all(unit["line_start"] == unit["line_end"] == 1 for unit in units)
    assert not units[1]["quote"].startswith("[00:01]")


@pytest.mark.parametrize("text", ["x" * 799 + "\r\n" + "B: next line.\r\n",
                                 "x" * 801, "x" * 1601,
                                 "前" * 799 + "\r\n" + "后续说话内容。\r\n"])
def test_hard_splits_do_not_lose_tail_or_split_crlf(text):
    units = build_evidence_units([evidence(text)])
    assert "".join(unit["quote"] for unit in units) == text
    assert all(4 <= len(unit["quote"].strip()) and len(unit["quote"]) <= 800 for unit in units)
    assert all(not unit["quote"].endswith("\r") for unit in units)
    assert all(not unit["quote"].startswith("\n") for unit in units)
    resolve_model_draft(model_draft(units[0]["unit_id"]), units)


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r", "\u2028", "\x85"])
def test_source_line_coordinates_agree_for_all_supported_line_endings(line_break):
    units = build_evidence_units([evidence(f"A: alpha{line_break}B: bravo{line_break}", line_start=10)], max_unit_chars=11)
    assert [(unit["line_start"], unit["line_end"]) for unit in units] == [(10, 10), (11, 11)]
    resolve_model_draft(model_draft(units[0]["unit_id"]), units)


def test_ids_only_reference_the_budgeted_context_not_full_chunk_or_transcript():
    transcript = "A: available budget evidence.\nB: confidential unselected tail.\n"
    chunks = chunk_transcript("m1", transcript)
    selected = retrieve(chunks, ["evidence"], max_chars=28, strategy="head")
    units = build_evidence_units(selected)
    assert "".join(unit["quote"] for unit in units) == transcript[:28]
    assert all(unit["char_end"] <= 28 for unit in units)
    full_unit = build_evidence_units(chunks)[0]
    with pytest.raises(ValueError, match="unknown evidence_id"):
        resolve_model_draft(model_draft(full_unit["unit_id"]), units)


def test_source_crop_start_coordinates_remain_absolute():
    original = "Unselected heading.\r\nA: selected source turn.\r\nB: unselected tail."
    start = original.index("A:")
    stop = original.index("B:")
    units = build_evidence_units([evidence(original[start:stop], char_start=start, line_start=2)])
    assert units[0]["char_start"] == start
    assert units[0]["char_end"] == stop
    assert units[0]["line_start"] == units[0]["line_end"] == 2
    assert original[start:stop] == units[0]["quote"]


@pytest.mark.parametrize("max_chars", [0, 1, 3, 801, True, 4.5])
def test_invalid_unit_budget_fails(max_chars):
    with pytest.raises(ValueError, match="max_unit_chars"):
        build_evidence_units([], max_unit_chars=max_chars)


def test_empty_or_uncitable_context_has_no_units():
    assert build_evidence_units([]) == []
    assert build_evidence_units([evidence("\r\n  ")]) == []
    assert build_evidence_units([evidence("yes")]) == []
    assert resolve_model_draft({"answer": [], "actions": []}, []) == {"answer": [], "actions": []}


@pytest.mark.parametrize("field,value", [("char_end", 1000), ("char_start", -1),
                                         ("line_end", 2), ("line_start", 0),
                                         ("char_start", True), ("text", None)])
def test_source_coordinates_cannot_expand_or_mislabel_supplied_context(field, value):
    chunk = evidence("A: source.\r\n")
    chunk[field] = value
    with pytest.raises(ValueError):
        build_evidence_units([chunk])


def test_builder_rejects_duplicate_chunk_or_conflicting_scope():
    chunk = evidence("A: original source.\n")
    with pytest.raises(ValueError, match="duplicate chunk_id"):
        build_evidence_units([chunk, deepcopy(chunk)])
    with pytest.raises(ValueError, match="scope"):
        build_evidence_units([chunk, evidence("B: foreign source.", meeting_id="m2", chunk_id="c2")])


@pytest.mark.parametrize("group", ["answer", "actions"])
def test_resolver_preserves_historical_copy_errors_as_exact_source(group):
    # Prior failures dropped repeated words, rewrote initialisms or changed a
    # correction's punctuation. None of those operations exist on this path.
    text = "[00:11] A: L_C_D_ is, is fifteen, no, twelve euros.\r\n"
    units = build_evidence_units([evidence(text)])
    raw = model_draft(units[0]["unit_id"], group=group)
    raw_copy, units_copy = deepcopy(raw), deepcopy(units)
    resolved = resolve_model_draft(raw, units)
    assert resolved[group][0]["citations"] == [{"chunk_id": "c1", "quote": text}]
    assert "evidence_ids" not in resolved[group][0]
    Draft.model_validate(resolved)
    assert raw == raw_copy
    assert units == units_copy


def test_multiple_source_units_stay_separate_not_a_fabricated_contiguous_quote():
    units = build_evidence_units([evidence("A: first source.", chunk_id="c1"),
                                  evidence("C: later source.", chunk_id="c3", char_start=200, line_start=8)])
    result = resolve_model_draft(model_draft(*(unit["unit_id"] for unit in units)), units)
    assert result["answer"][0]["citations"] == [
        {"chunk_id": "c1", "quote": "A: first source."},
        {"chunk_id": "c3", "quote": "C: later source."},
    ]


@pytest.mark.parametrize("ids", [[], [""], [" "], [None], [3], "unit", None])
def test_resolver_rejects_empty_wrong_type_ids(ids):
    units = build_evidence_units([evidence("A: original source.")])
    raw = {"answer": [{"text": "claim", "evidence_ids": ids}]}
    with pytest.raises(ValueError):
        resolve_model_draft(raw, units)


def test_resolver_rejects_duplicate_padded_unrelated_and_foreign_ids():
    units = build_evidence_units([evidence("A: original source.")])
    identifier = units[0]["unit_id"]
    foreign = build_evidence_units([evidence("A: original source.", meeting_id="other")])[0]["unit_id"]
    for ids in ([identifier, identifier], [f" {identifier}"], ["eu_unknown"], [foreign]):
        with pytest.raises(ValueError):
            resolve_model_draft(model_draft(*ids), units)


def test_resolver_rejects_more_than_five_citations_per_item_but_allows_five():
    units = build_evidence_units([evidence(f"A: source number {i}.", chunk_id=f"c{i}") for i in range(6)])
    identifiers = [unit["unit_id"] for unit in units]
    Draft.model_validate(resolve_model_draft(model_draft(*identifiers[:5]), units))
    with pytest.raises(ValueError, match="one to five"):
        resolve_model_draft(model_draft(*identifiers), units)


def test_resolver_does_not_allow_legacy_or_dual_citation_fields():
    units = build_evidence_units([evidence("A: original source.")])
    for citations in ([], [{"chunk_id": "c1", "quote": "a made-up quotation"}]):
        raw = model_draft(units[0]["unit_id"])
        raw["answer"][0]["citations"] = citations
        with pytest.raises(ValueError, match="not supply citations"):
            resolve_model_draft(raw, units)


def test_resolver_rejects_bad_registry_duplicates_scope_conflicts_and_tampering():
    units = build_evidence_units([evidence("A: original source.")])
    foreign = build_evidence_units([evidence("B: foreign source.", meeting_id="other", chunk_id="c2")])
    with pytest.raises(ValueError, match="scope"):
        resolve_model_draft({}, units + foreign)
    with pytest.raises(ValueError, match="duplicate"):
        resolve_model_draft({}, units + units)
    for field, value in (("quote", "A: invented source."), ("chunk_id", "outside"),
                         ("char_end", 900), ("line_start", 2), ("unit_id", "")):
        corrupted = deepcopy(units)
        corrupted[0][field] = value
        with pytest.raises(ValueError):
            resolve_model_draft({}, corrupted)


@pytest.mark.parametrize("raw", [None, [], {"answer": {}}, {"answer": [None]},
                                {"actions": [{"title": "missing evidence IDs"}]}])
def test_resolver_rejects_malformed_draft_shape(raw):
    with pytest.raises(ValueError):
        resolve_model_draft(raw, [])


def test_unit_metadata_is_clipped_without_inventing_quote_timestamps():
    text = "First source statement.\nSecond source statement.\n"
    source = evidence(text, char_start=100)
    source["segments"] = [
        {"char_start": 100, "char_end": 100 + len(text), "speaker": "Source Speaker",
         "topic": "Original topic", "timestamp_start": 12.5, "timestamp_end": 80},
        {"char_start": 500, "char_end": 600, "speaker": "Unselected Speaker",
         "topic": "Unselected topic", "timestamp_start": 999},
    ]
    units = build_evidence_units([source], max_unit_chars=25)
    assert len(units) == 2
    for unit in units:
        assert unit["source_metadata"] == [{
            "char_start": unit["char_start"], "char_end": unit["char_end"],
            "speaker": "Source Speaker", "topic": "Original topic",
            "timestamp_start": 12.5, "timestamp_end": 80,
            "timestamp_basis": "source_segment_recording_seconds",
        }]
    assert "Unselected" not in json.dumps(units)
    restored = json.loads(json.dumps(units, sort_keys=True))
    resolve_model_draft(model_draft(restored[0]["unit_id"]), restored)


def test_unit_metadata_binds_identity_and_does_not_fill_unknown_annotations():
    source = evidence("Actual source with no embedded speaker prefix.")
    plain = build_evidence_units([source])[0]
    source["segments"] = [{"char_start": 0, "char_end": len(source["text"]), "speaker": "Alice"}]
    annotated = build_evidence_units([source])[0]
    assert annotated["unit_id"] != plain["unit_id"]
    tampered = deepcopy(annotated)
    tampered["source_metadata"][0]["speaker"] = "Bob"
    with pytest.raises(ValueError, match="identifier"):
        resolve_model_draft(model_draft(tampered["unit_id"]), [tampered])
    source["segments"][0].pop("speaker")
    source["speaker"] = "Chunk summary must not override unknown turn"
    assert build_evidence_units([source])[0] == plain


def test_chunk_summary_fallback_is_marked_as_coarser_source_metadata():
    source = evidence("The source was provided without turn annotations.")
    source.update(speakers=["Alice", "Bob"], topic="Planning", timestamp_start=45)
    unit = build_evidence_units([source])[0]
    assert unit["source_metadata"] == [{
        "char_start": 0, "char_end": len(source["text"]), "metadata_scope": "source_chunk",
        "speakers": ["Alice", "Bob"], "topic": "Planning", "timestamp_start": 45,
        "timestamp_basis": "source_chunk_recording_seconds",
    }]
