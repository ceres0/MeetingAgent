"""Source provenance, bounded dependency context and adaptive overlap behavior."""

from dataclasses import replace

import pytest

from meeting_agent.chunk_context import (
    build_child_search_text,
    choose_parent_overlap,
    dependency_reason,
    enrich_child_context,
    render_child_search_text,
)
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig
from meeting_agent.schemas import Chunk, TranscriptSegment


def _chunk(transcript, start, end, *, name="c", speaker=None, topic=None, segments=()):
    return Chunk(chunk_id=name, meeting_id="m", ordinal=0, text=transcript[start:end],
                 char_start=start, char_end=end, line_start=1 + transcript.count("\n", 0, start),
                 line_end=1 + transcript.count("\n", 0, end - 1), speaker=speaker,
                 speakers=[speaker] if speaker else [], topic=topic, segments=list(segments))


def _pair(transcript, boundary, **kwargs):
    parent = _chunk(transcript, 0, len(transcript), name="p")
    child = _chunk(transcript, boundary, len(transcript), **kwargs)
    return child, parent


@pytest.mark.parametrize("question,answer", [
    ("Alice: Is the price conditional on an annual contract?\n", "Bob: Yes.\n"),
    ("Alice: Was the monthly license fee included?\n", "Bob: No.\n"),
    ("张三：只有年付客户有折扣吗？\n", "李四：是的。\n"),
    ("张三：这包含服务费吗？\n", "李四：不是。\n"),
])
def test_short_answers_copy_the_question_without_rewriting_the_answer(question, answer):
    transcript = question + answer
    child, parent = _pair(transcript, len(question))
    result = build_child_search_text(child, parent, transcript)
    assert result.reason == "short_acknowledgement"
    assert len(result.context_spans) == 1
    span = result.context_spans[0]
    assert (span.char_start, span.char_end, span.role) == (0, len(question), "question")
    assert question in result.search_text
    assert result.search_text.endswith("Current utterance:\n" + answer)
    assert child.text == answer


def test_numeric_answer_requires_an_adjacent_question():
    question = "Alice: What is the annual price before the service charge?\n"
    transcript = question + "Bob: $2,500.\n"
    child, parent = _pair(transcript, len(question))
    result = build_child_search_text(child, parent, transcript)
    assert result.reason == "numeric_answer"
    assert result.context_spans[0].role == "question"
    statement = "Alice: We still need to discuss pricing.\n"
    transcript = statement + "Bob: $2,500.\n"
    child, parent = _pair(transcript, len(statement))
    result = build_child_search_text(child, parent, transcript)
    assert result.context_spans == ()
    assert result.search_text == child.text
    assert result.skipped_reason == "numeric_fragment_without_adjacent_question"


def test_deictic_financial_condition_remains_verbatim_and_does_not_invent_a_fact():
    first = "Alice: The rebate applies only to annual plans.\n"
    second = "Bob: It is excluded from monthly billing.\n"
    transcript = first + second
    child, parent = _pair(transcript, len(first), speaker="Bob")
    original = child.model_dump()
    result = build_child_search_text(child, parent, transcript)
    assert result.reason == "deictic_opening"
    assert result.search_text == (
        f"Context (source chars 0:{len(first)}; antecedent):\n{first}"
        f"\nCurrent utterance:\n{second}"
    )
    assert child.model_dump() == original
    assert "Alice" not in child.speakers


@pytest.mark.parametrize("fragment", ["But the discount needs approval.", "Therefore the estimate changes.", "因为还需要审批。"])
def test_connective_fragments_preserve_previous_clause(fragment):
    first = "Alice: The draft budget includes the discount.\n"
    transcript = first + fragment
    child, parent = _pair(transcript, len(first), speaker="Alice")
    result = build_child_search_text(child, parent, transcript)
    assert result.reason == "connective_opening"
    assert first in result.search_text
    assert result.search_text.endswith("Current utterance (speaker metadata: Alice):\n" + fragment)


def test_long_turn_continuation_uses_only_current_child_speaker_metadata():
    first = "Alice: Annual billing includes the service fee. "
    second = "It excludes any on-site visits."
    transcript = first + second
    child, parent = _pair(transcript, len(first), speaker="Alice")
    result = build_child_search_text(child, parent, transcript)
    assert result.search_text.endswith("Current utterance (speaker metadata: Alice):\n" + second)
    assert result.context_spans[0].char_end == child.char_start
    assert child.char_start == len(first)
    assert child.text == second


def test_no_dependency_adds_no_context_and_does_not_drop_an_independent_short_fact():
    first = "Alice: The annual budget is approved.\n"
    transcript = first + "Bob: Ship Friday.\n"
    child, parent = _pair(transcript, len(first))
    result = build_child_search_text(child, parent, transcript)
    assert result.context_spans == ()
    assert result.reason is None
    assert result.search_text == child.text


def test_complete_antecedent_is_kept_or_skipped_never_sliced_to_fit_budget():
    first = "Alice: This price is valid only if annual billing and the minimum quantity are both accepted.\n"
    transcript = first + "Bob: Yes.\n"
    child, parent = _pair(transcript, len(first))
    result = build_child_search_text(child, parent, transcript, max_context_chars=len(first) - 1)
    assert result.context_spans == ()
    assert result.search_text == child.text
    assert result.skipped_reason == "complete_antecedent_exceeds_budget"
    result = build_child_search_text(child, parent, transcript, max_context_chars=len(first))
    assert sum(span.char_end - span.char_start for span in result.context_spans) == len(first)


def test_one_hop_context_stays_bounded_and_copies_source_intervals_exactly():
    first = "Alice: The annual plan costs $400. "
    second = "It includes support.\n"
    third = "Bob: That needs approval.\n"
    transcript = first + second + third
    child, parent = _pair(transcript, len(first + second))
    result = build_child_search_text(child, parent, transcript)
    assert len(result.context_spans) == 2
    assert result.context_spans[0].char_start == 0
    for span in result.context_spans:
        assert transcript[span.char_start:span.char_end] in result.search_text
    limited = build_child_search_text(child, parent, transcript, max_context_chars=len(second))
    assert len(limited.context_spans) == 1
    assert limited.context_spans[0].char_start == len(first)
    assert limited.context_spans[0].char_end == child.char_start


def test_context_never_crosses_canonical_parent_boundary():
    first = "Alice: Has the earlier budget passed?\n"
    transcript = first + "Bob: Yes.\n"
    child = _chunk(transcript, len(first), len(transcript))
    parent = _chunk(transcript, len(first), len(transcript), name="p")
    result = build_child_search_text(child, parent, transcript)
    assert result.context_spans == ()
    assert result.skipped_reason == "no_previous_source_in_topic"


def test_explicit_topic_annotation_isolation_even_if_caller_passes_broad_parent():
    first = "Alice: Is finance ready?\n"
    transcript = first + "Bob: Yes.\n"
    segments = [TranscriptSegment(char_start=0, char_end=len(first), topic="Finance"),
                TranscriptSegment(char_start=len(first), char_end=len(transcript), topic="Launch")]
    parent = _chunk(transcript, 0, len(transcript), name="p", segments=segments)
    child = _chunk(transcript, len(first), len(transcript), topic="Launch")
    assert build_child_search_text(child, parent, transcript).context_spans == ()


def test_repeated_explicit_heading_blocks_context_even_when_topic_name_repeats():
    first = "Topic: Budget\nAlice: Is the price approved?\nTopic: Budget\n"
    transcript = first + "Bob: Yes.\n"
    child, parent = _pair(transcript, len(first), topic="Budget")
    assert build_child_search_text(child, parent, transcript).context_spans == ()


@pytest.mark.parametrize("budget", [-1, True, 0.5])
def test_invalid_context_budget_is_rejected(budget):
    transcript = "Alice: Ready?\nBob: Yes."
    child, parent = _pair(transcript, transcript.index("Bob"))
    with pytest.raises(ValueError, match="nonnegative integer"):
        build_child_search_text(child, parent, transcript, max_context_chars=budget)


def test_mismatching_source_or_parent_is_rejected():
    transcript = "Alice: Ready?\nBob: Yes."
    child, parent = _pair(transcript, transcript.index("Bob"))
    with pytest.raises(ValueError, match="authoritative source"):
        build_child_search_text(child.model_copy(update={"text": "invented"}), parent, transcript)
    with pytest.raises(ValueError, match="canonical parent"):
        build_child_search_text(child, parent.model_copy(update={"char_end": len(transcript) - 1}), transcript)


def test_enrichment_preserves_source_fields_and_is_idempotent():
    first = "[00:00:02] Alice: Is the price conditional on annual billing?\n"
    transcript = first + "[00:00:04] Bob: Yes.\n"
    parent = _chunk(transcript, 0, len(transcript), name="p")
    children = [_chunk(transcript, 0, len(first), name="c1", speaker="Alice"),
                _chunk(transcript, len(first), len(transcript), name="c2", speaker="Bob")]
    children = [child.model_copy(update={"parent_id": "p", "timestamp_start": 2 if index == 0 else 4})
                for index, child in enumerate(children)]
    hierarchy = ChunkHierarchy(children, [parent], {}, transcript, ChunkingConfig())
    original = [child.model_dump() for child in hierarchy.children]
    enriched, diagnostics = enrich_child_context(hierarchy)
    assert [child.model_dump() for child in hierarchy.children] == original
    assert enriched is not hierarchy
    assert diagnostics["enriched_children"] == 1
    assert enriched.children[0].search_text is None
    enriched_child = enriched.children[1]
    assert enriched_child.search_text == render_child_search_text(enriched_child, transcript, enriched_child.search_context_spans)
    assert enriched_child.speaker == "Bob"
    assert enriched_child.speakers == ["Bob"]
    assert enriched_child.timestamp_start == 4
    index_fields = {"search_text", "search_context_spans", "search_context_reason"}
    assert enriched_child.model_dump(exclude=index_fields) == children[1].model_dump(exclude=index_fields)
    repeated, repeated_diagnostics = enrich_child_context(enriched)
    assert repeated.children == enriched.children
    assert repeated_diagnostics == diagnostics


@pytest.mark.parametrize("strategy", ["window", "flat"])
def test_enrichment_skips_noncanonical_return_strategies(strategy):
    transcript = "Alice: Ready?\nBob: Yes."
    child, parent = _pair(transcript, transcript.index("Bob"))
    hierarchy = ChunkHierarchy([child], [parent], {}, transcript, ChunkingConfig(parent_strategy=strategy))
    result, diagnostics = enrich_child_context(hierarchy)
    assert result.children == hierarchy.children
    assert diagnostics["skipped_reasons"] == {"requires_canonical_topic_parents": 1}
    assert diagnostics["enriched_children"] == 0


def test_enrichment_diagnoses_missing_canonical_mapping():
    transcript = "Alice: Ready?\nBob: Yes."
    child, parent = _pair(transcript, transcript.index("Bob"))
    hierarchy = ChunkHierarchy([child], [parent], {}, transcript, ChunkingConfig())
    _, diagnostics = enrich_child_context(hierarchy)
    assert diagnostics["skipped_reasons"] == {"missing_containing_canonical_parent": 1}


def test_adaptive_overlap_selects_question_on_left_or_short_reply_on_right():
    first = "Alice: Does annual billing include the support fee?\n"
    transcript = first + "Bob: Yes.\n"
    left = _chunk(transcript, 0, len(first), name="p1")
    right = _chunk(transcript, len(first), len(transcript), name="p2")
    parents = [left, right]
    proposal = choose_parent_overlap(right, parents, [], transcript)
    assert proposal.left_span.char_start == 0
    assert proposal.left_span.char_end == len(first)
    assert proposal.right_span is None
    proposal = choose_parent_overlap(left, parents, [], transcript)
    assert proposal.right_span.char_start == len(first)
    assert proposal.right_span.char_end == len(transcript)
    assert proposal.left_span is None


def test_adaptive_overlap_respects_explicit_boundaries_topics_and_budget():
    first = "Alice: Does annual billing include the support fee?\n"
    transcript = first + "Bob: Yes.\n"
    left = _chunk(transcript, 0, len(first), name="p1")
    right = _chunk(transcript, len(first), len(transcript), name="p2")
    assert choose_parent_overlap(right, [left, right], [], transcript, max_context_chars=10).left_span is None
    assert choose_parent_overlap(right, [left, right], [], transcript, explicit_boundaries=(len(first),)).left_span is None
    topic_left = left.model_copy(update={"topic": "Finance"})
    topic_right = right.model_copy(update={"topic": "Launch"})
    assert choose_parent_overlap(topic_right, [topic_left, topic_right], [], transcript).left_span is None
    units = [TranscriptSegment(char_start=0, char_end=len(first), topic="Finance"),
             TranscriptSegment(char_start=len(first), char_end=len(transcript), topic="Launch")]
    assert choose_parent_overlap(right, [left, right], units, transcript).left_span is None


def test_adaptive_overlap_uses_first_sentence_even_when_parent_continues_discussion():
    first = "Alice: Does annual billing include the support fee?\n"
    transcript = first + "Bob: Yes.\nAlice: " + "We should confirm the service levels. " * 10
    left = _chunk(transcript, 0, len(first), name="p1")
    right = _chunk(transcript, len(first), len(transcript), name="p2")
    proposal = choose_parent_overlap(right, [left, right], [], transcript)
    assert proposal.left_span.char_start == 0
    assert proposal.left_span.char_end == len(first)
    assert proposal.reason == "short_acknowledgement"


def test_adaptive_overlap_leaves_independent_edges_alone():
    first = "Alice: The annual plan costs $400.\n"
    transcript = first + "Bob: Deployment starts Friday.\n"
    left = _chunk(transcript, 0, len(first), name="p1")
    right = _chunk(transcript, len(first), len(transcript), name="p2")
    for parent in [left, right]:
        proposal = choose_parent_overlap(parent, [left, right], [], transcript)
        assert proposal.left_span is None
        assert proposal.right_span is None
        assert proposal.reason is None


def test_empty_hierarchy_has_stable_zero_diagnostics():
    hierarchy = ChunkHierarchy([], [], {}, "", ChunkingConfig())
    result, diagnostics = enrich_child_context(hierarchy)
    assert result.children == []
    assert diagnostics["enriched_children"] == 0
    assert diagnostics["added_source_characters"] == 0
    with pytest.raises(ValueError, match="nonnegative integer"):
        enrich_child_context(replace(hierarchy, config=ChunkingConfig(parent_strategy="flat")), max_context_chars=-1)


@pytest.mark.parametrize("text", ["Bob: We should ship Friday.", "Alice: Is the price approved?",
                                  "A complete independent statement.", "Bob: No decision was reached.",
                                  "Alice: Right alignment is required."])
def test_dependency_detector_does_not_mark_independent_statements_or_questions(text):
    assert dependency_reason(text) is None
