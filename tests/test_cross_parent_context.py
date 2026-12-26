"""Source-only context scopes, whole antecedents and honest provenance."""

from copy import deepcopy
from dataclasses import replace

import pytest

from meeting_agent.chunk_context import ContextSpan, render_child_search_text
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, _chunk, _structure
from meeting_agent.cross_parent_context import build_model_contexts
from meeting_agent.schemas import TranscriptSegment


def _hierarchy(lines, *, parent_starts=(), annotations=(), bare_metadata=False):
    transcript = "".join(lines)
    _, segments = _structure(transcript, list(annotations))
    if bare_metadata:
        segments = []
    parent_edges = [0, *parent_starts, len(transcript)]
    parents = [_chunk("meeting", transcript, start, end, index, segments, "p")
               for index, (start, end) in enumerate(zip(parent_edges, parent_edges[1:], strict=False))]
    children, start = [], 0
    for index, line in enumerate(lines):
        end = start + len(line)
        child = _chunk("meeting", transcript, start, end, index, segments, "c")
        parent = next(parent for parent in parents if parent.char_start <= start < end <= parent.char_end)
        children.append(child.model_copy(update={"parent_id": parent.chunk_id}))
        start = end
    return ChunkHierarchy(children, parents, {}, transcript, ChunkingConfig())


def _last(hierarchy, **kwargs):
    contexts, diagnostics = build_model_contexts(hierarchy, **kwargs)
    return contexts[hierarchy.children[-1].chunk_id], diagnostics


@pytest.mark.parametrize("opening", ["It requires approval.", "Well, um, that requires approval.", "所以需要批准。"])
def test_same_policy_in_both_modes_inside_one_parent(opening):
    hierarchy = _hierarchy(["Alice: The proposed budget is conditional.\n", f"Bob: {opening}\n"])
    within, _ = _last(hierarchy, allow_cross_parent=False)
    across, _ = _last(hierarchy, allow_cross_parent=True)
    assert within == across
    assert within["source_spans"] == [{"char_start": 0, "char_end": len(hierarchy.children[0].text), "role": "antecedent"}]
    assert within["added_source_chars"] == len(hierarchy.children[0].text)
    assert within["reason"] in {"deictic_opening", "connective_opening"}


def test_cross_parent_mode_copies_entire_ack_chain_and_nearest_substantive_unit():
    lines = ["Alice: The receiver processes commands locally.\n", "Bob: Yeah.\n", "Carol: Mm-hmm.\n",
             "Alice: Right.\n", "Bob: Okay.\n", "Carol: Um.\n", "Dave: So the processing stays there.\n"]
    hierarchy = _hierarchy(lines, parent_starts=[len(lines[0])])
    within, _ = _last(hierarchy, allow_cross_parent=False)
    across, diagnostics = _last(hierarchy, allow_cross_parent=True)
    assert within["source_spans"] == []
    assert within["skipped_reason"] == "source_fence_before_substantive_antecedent"
    assert across["added_source_chars"] == len("".join(lines[:-1]))
    assert len(across["source_spans"]) == 6
    assert across["source_spans"][0]["role"] == "antecedent"
    assert all(span["role"] == "previous_clause" for span in across["source_spans"][1:])
    assert across["crossed_parent_boundary"] is True
    assert diagnostics["crossed_parent_children"] == 1
    assert across["text"].endswith("Current utterance:\n" + lines[-1])


def test_chain_bound_is_source_characters_not_a_fixed_hop_count():
    lines = ["A: The cost excludes tax.\n"] + ["B: Yes.\n"] * 12 + ["C: That needs confirmation.\n"]
    result, _ = _last(_hierarchy(lines, parent_starts=[len(lines[0])]), allow_cross_parent=True)
    assert len(result["source_spans"]) == 13
    assert result["added_source_chars"] < 400


@pytest.mark.parametrize("answer", ["Bob: Yes.\n", "Bob: 300.\n", "李四：是的。\n"])
def test_short_answers_require_an_immediately_adjacent_explicit_question(answer):
    result, _ = _last(_hierarchy(["Alice: Is the amount approved?\n", answer]), allow_cross_parent=True)
    assert result["source_spans"][0]["role"] == "question"
    result, _ = _last(_hierarchy(["Alice: The amount is approved.\n", answer]), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["skipped_reason"] == "answer_without_adjacent_explicit_question"
    result, _ = _last(_hierarchy(["Alice: Is the amount approved?\n", "Carol: Yeah.\n", answer]), allow_cross_parent=True)
    assert result["source_spans"] == []


def test_pure_acks_without_a_substantive_antecedent_are_not_promoted():
    result, _ = _last(_hierarchy(["A: Okay.\n", "B: Right.\n", "C: This changes things.\n"]), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["skipped_reason"] == "no_substantive_antecedent"


def test_substantive_sentence_is_not_skipped_as_a_backchannel():
    lines = ["A: An old proposal existed.\n", "B: Right, the amended proposal costs less.\n", "C: That needs approval.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert result["source_spans"] == [{"char_start": len(lines[0]), "char_end": len("".join(lines[:2])), "role": "antecedent"}]


@pytest.mark.parametrize("child", ["B: The speaker supports Bluetooth.\n", "B: Yes, the speaker supports Bluetooth.\n", "B: Ship Friday.\n"])
def test_self_contained_statements_do_not_get_context(child):
    result, _ = _last(_hierarchy(["A: We discussed the remote control.\n", child]), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["reason"] is None


def test_explicit_topic_change_is_a_fence_even_inside_one_parent():
    lines = ["A: The budget passed.\n", "B: That requires approval.\n"]
    boundary = len(lines[0])
    annotations = [TranscriptSegment(char_start=0, char_end=boundary, topic="Budget"),
                   TranscriptSegment(char_start=boundary, char_end=len("".join(lines)), topic="Release")]
    result, _ = _last(_hierarchy(lines, annotations=annotations), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["scope_floor"] == boundary


def test_same_source_topic_continues_across_an_inferred_parent():
    lines = ["A: The budget passed.\n", "B: That requires approval.\n"]
    annotations = [TranscriptSegment(char_start=0, char_end=len("".join(lines)), topic="Budget")]
    result, _ = _last(_hierarchy(lines, annotations=annotations, parent_starts=[len(lines[0])]), allow_cross_parent=True)
    assert result["crossed_parent_boundary"]


def test_revisited_topic_label_never_rejoins_earlier_region():
    lines = ["A: The budget passed.\n", "B: Yeah.\n", "C: That requires approval.\n"]
    ends = [0, len(lines[0]), len("".join(lines[:2])), len("".join(lines))]
    annotations = [TranscriptSegment(char_start=ends[index], char_end=ends[index + 1], topic=topic)
                   for index, topic in enumerate(["Budget", "Release", "Budget"])]
    result, _ = _last(_hierarchy(lines, annotations=annotations), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["scope_floor"] == ends[2]


@pytest.mark.parametrize("heading", ["Topic: Budget\n", "## 议题：预算\r\n"])
def test_repeated_heading_instances_are_fences(heading):
    lines = [heading, "A: The budget passed.\n", heading, "B: That needs approval.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["scope_floor"] == len("".join(lines[:-1]))


def test_oversized_complete_antecedent_chain_is_skipped_without_truncation():
    lines = ["A: " + "conditional " * 35 + "approval.\n", "B: Yes.\n", "C: That is conditional.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["skipped_reason"] == "complete_antecedent_chain_exceeds_budget"
    assert result["text"] == lines[-1]


def test_exact_budget_retains_full_source_but_one_character_less_does_not():
    lines = ["A: The budget includes services.\n", "B: Right.\n", "C: That needs approval.\n"]
    hierarchy = _hierarchy(lines)
    length = len("".join(lines[:-1]))
    included, _ = _last(hierarchy, allow_cross_parent=True, max_context_chars=length)
    excluded, _ = _last(hierarchy, allow_cross_parent=True, max_context_chars=length - 1)
    assert included["added_source_chars"] == length
    assert excluded["source_spans"] == []


def test_no_recursive_resolution_of_substantive_dependency():
    lines = ["A: The budget is conditional.\n", "B: It includes only services.\n", "C: That needs approval.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert len(result["source_spans"]) == 1
    assert result["source_spans"][0]["char_start"] == len(lines[0])


def test_missing_metadata_does_not_invent_times_or_speakers():
    hierarchy = _hierarchy(["The discount applies to annual plans.\n", "It excludes monthly plans.\n"], bare_metadata=True)
    result, _ = _last(hierarchy, allow_cross_parent=True)
    assert result["source_spans"]
    assert result["timestamp_status"] == "unknown_no_silence_inferred"
    assert "speaker metadata" not in result["text"]
    assert hierarchy.children[-1].speaker is None


def test_time_guard_requires_observed_end_and_start_not_start_spacing():
    lines = ["A: The budget passed.\n", "B: That needs approval.\n"]
    boundary, end = len(lines[0]), len("".join(lines))
    def hierarchy(first_end):
        return _hierarchy(lines, annotations=[
            TranscriptSegment(char_start=0, char_end=boundary, timestamp_start=0, timestamp_end=first_end),
            TranscriptSegment(char_start=boundary, char_end=end, timestamp_start=200, timestamp_end=210)])
    result, diagnostics = _last(hierarchy(10), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert diagnostics["observed_time_gap_count"] == 1
    result, diagnostics = _last(hierarchy(None), allow_cross_parent=True)
    assert result["source_spans"]
    assert diagnostics["observed_time_gap_count"] == 0
    assert result["timestamp_status"] == "unknown_no_silence_inferred"


def test_unicode_crlf_offsets_and_source_immutability():
    lines = ["张三：预算包括支持服务。\r\n", "李四：嗯。\r\n", "王五：所以需要审批。\r\n"]
    hierarchy = _hierarchy(lines, parent_starts=[len(lines[0])])
    before = deepcopy(hierarchy)
    result, _ = _last(hierarchy, allow_cross_parent=True)
    assert result["added_source_chars"] == len("".join(lines[:-1]))
    assert result["text"] == render_child_search_text(hierarchy.children[-1], hierarchy.transcript,
        [ContextSpan(**span) for span in result["source_spans"]])
    assert result["source_spans"][1]["role"] == "previous_clause"
    assert hierarchy == before
    assert all(child.search_text is None for child in hierarchy.children)


@pytest.mark.parametrize("fault", ["child_text", "parent_text", "meeting", "gap", "parent_id", "metadata", "metadata_bounds", "duplicate_id"])
def test_rejects_authority_partition_or_metadata_mismatch(fault):
    hierarchy = _hierarchy(["A: The price is conditional.\n", "B: It excludes shipping.\n"])
    child = hierarchy.children[-1]
    if fault == "child_text":
        hierarchy.children[-1] = child.model_copy(update={"text": "invented"})
    elif fault == "parent_text":
        hierarchy.parents[0] = hierarchy.parents[0].model_copy(update={"text": "invented"})
    elif fault == "meeting":
        hierarchy.children[-1] = child.model_copy(update={"meeting_id": "another"})
    elif fault == "gap":
        hierarchy.children = hierarchy.children[1:]
    elif fault == "parent_id":
        hierarchy.children[-1] = child.model_copy(update={"parent_id": "unknown"})
    elif fault == "metadata":
        hierarchy.children[-1] = child.model_copy(update={"speaker": "invented"})
    elif fault == "metadata_bounds":
        segment = child.segments[0].model_copy(update={"char_start": 0})
        hierarchy.children[-1] = child.model_copy(update={"segments": [segment]})
    elif fault == "duplicate_id":
        hierarchy.children[-1] = child.model_copy(update={"chunk_id": hierarchy.children[0].chunk_id})
    with pytest.raises(ValueError):
        build_model_contexts(hierarchy, allow_cross_parent=True)


def test_same_aggregate_but_different_source_annotations_are_rejected():
    hierarchy = _hierarchy(["A: The price is conditional.\n", "B: It excludes shipping.\n"])
    child = hierarchy.children[-1]
    changed = child.segments[0].model_copy(update={"timestamp_start": 5})
    hierarchy.children[-1] = child.model_copy(update={"segments": [changed], "timestamp_start": 5})
    with pytest.raises(ValueError, match="source metadata disagree"):
        build_model_contexts(hierarchy, allow_cross_parent=True)


def test_mid_sentence_child_boundary_does_not_make_a_partial_antecedent():
    hierarchy = _hierarchy(["A: The proposed plan is costly and ", "it requires approval.\n"])
    result, _ = _last(hierarchy, allow_cross_parent=True)
    assert result["source_spans"] == []


def test_complete_sentence_inside_one_utterance_can_be_antecedent():
    lines = ["A: The proposed plan is costly. ", "It requires approval.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert result["source_spans"] == [{"char_start": 0, "char_end": len(lines[0]), "role": "antecedent"}]


@pytest.mark.parametrize("budget", [True, -1, 401, 1.5])
def test_budget_rejects_noninteger_negative_or_more_than400(budget):
    with pytest.raises(ValueError, match="between 0 and 400"):
        _last(_hierarchy(["A: That matters.\n"]), allow_cross_parent=True, max_context_chars=budget)


def test_empty_source_and_disabled_budget_are_defined():
    hierarchy = ChunkHierarchy([], [], {}, "", ChunkingConfig())
    contexts, diagnostics = build_model_contexts(hierarchy, allow_cross_parent=True)
    assert contexts == {}
    assert diagnostics["child_count"] == 0
    result, _ = _last(_hierarchy(["A: It matters.\n"]), allow_cross_parent=True, max_context_chars=0)
    assert result["skipped_reason"] == "disabled_by_budget"


def test_noncanonical_parent_view_is_rejected():
    hierarchy = _hierarchy(["A: It matters.\n"])
    hierarchy.config = replace(hierarchy.config, parent_strategy="window")
    with pytest.raises(ValueError, match="canonical topic parents"):
        build_model_contexts(hierarchy, allow_cross_parent=True)


@pytest.mark.parametrize("ack", ["Yeah, that's right.", "Yeah, that’s right.", "That is correct.", "I agree.", "Of course."])
def test_stock_ack_phrases_are_skipped_with_the_complete_chain(ack):
    lines = ["A: The processor remains in the receiver.\n", f"B: {ack}\n", "C: So it executes the command there.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert len(result["source_spans"]) == 2
    assert result["source_spans"][0]["char_start"] == 0


def test_ack_phrase_with_substantive_continuation_is_not_discarded():
    lines = ["A: The first design used radio.\n", "B: I agree that Bluetooth is needed.\n", "C: That needs approval.\n"]
    result, _ = _last(_hierarchy(lines), allow_cross_parent=True)
    assert len(result["source_spans"]) == 1
    assert result["source_spans"][0]["char_start"] == len(lines[0])


def test_explicit_parent_topics_are_honored_when_segment_annotations_are_missing():
    lines = ["The budget passed.\n", "That requires approval.\n"]
    hierarchy = _hierarchy(lines, parent_starts=[len(lines[0])], bare_metadata=True)
    hierarchy.parents[0] = hierarchy.parents[0].model_copy(update={"topic": "Budget"})
    hierarchy.parents[1] = hierarchy.parents[1].model_copy(update={"topic": "Release"})
    result, _ = _last(hierarchy, allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["scope_floor"] == len(lines[0])


@pytest.mark.parametrize("statement", [
    "So, the next topic is the launch budget.",
    "However, moving on to packaging.",
    "That said, our next agenda item is staffing.",
    "So, this is the end of this discussion.",
    "所以接下来讨论包装。",
])
def test_same_speaker_explicit_transition_does_not_invent_cross_topic_dependency(statement):
    lines = ["Alice: The remote uses Bluetooth.\n", f"Alice: {statement}\n"]
    result, _ = _last(_hierarchy(lines, parent_starts=[len(lines[0])]), allow_cross_parent=True)
    assert result["source_spans"] == []
    assert result["skipped_reason"] == "self_contained_topic_transition"
    assert "Bluetooth" not in result["text"]
