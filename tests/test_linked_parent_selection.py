"""Source-supported pairing changes only parent priority under fixed budgets."""

from copy import deepcopy
from dataclasses import replace

import pytest

from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, _chunk, _structure
from meeting_agent.linked_parent_selection import pack_linked_parent_context
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.schemas import TranscriptSegment


def _hierarchy(lines, *, groups=None, annotations=()):
    transcript = "".join(lines)
    _, segments = _structure(transcript, list(annotations))
    groups = list(range(len(lines))) if groups is None else groups
    edges = [0]
    offset = 0
    for index, line in enumerate(lines):
        if index and groups[index] != groups[index - 1]:
            edges.append(offset)
        offset += len(line)
    edges.append(offset)
    parents = [_chunk("meeting", transcript, low, high, index, segments, "p")
               for index, (low, high) in enumerate(zip(edges, edges[1:], strict=False))]
    children, offset = [], 0
    for index, line in enumerate(lines):
        end = offset + len(line)
        parent = next(parent for parent in parents if parent.char_start <= offset < end <= parent.char_end)
        child = _chunk("meeting", transcript, offset, end, index, segments, "c")
        children.append(child.model_copy(update={"parent_id": parent.chunk_id}))
        offset = end
    return ChunkHierarchy(children, parents, {}, transcript, ChunkingConfig())


def _rows(hierarchy, indices):
    return [{"chunk_id": hierarchy.children[index].chunk_id} for index in indices]


def _pair_fixture():
    return _hierarchy(["A: The budget excludes shipping.\n", "B: That needs approval.\n", "C: The launch is Friday.\n"])


def _baseline_trace(trace):
    return {key: value for key, value in trace.items() if key != "linked_selection"}


def test_pair_promotes_existing_dependent_parent_using_original_rank_priority():
    hierarchy = _pair_fixture()
    rows = _rows(hierarchy, [0, 2, 1])
    actual, trace = pack_linked_parent_context(hierarchy, rows, "approval", top_k=2)
    expected, expected_trace = pack_parent_context(hierarchy, _rows(hierarchy, [0, 1, 2]), "approval", top_k=2)
    assert actual == expected
    assert _baseline_trace(trace) == expected_trace
    selection = trace["linked_selection"]
    assert selection["initial_candidates"] == rows
    assert selection["packing_parent_priority"] == [parent.chunk_id for parent in hierarchy.parents]
    assert selection["original_parent_priority"] == [hierarchy.parents[index].chunk_id for index in [0, 2, 1]]
    assert [row["chunk_id"] for row in selection["original_candidate_ranks"]] == [row["chunk_id"] for row in rows]
    assert [row["rank"] for row in selection["original_candidate_ranks"]] == [1, 2, 3]
    assert len(selection["linked_pairs"]) == 1
    support = selection["linked_pairs"][0]["supports"][0]
    assert support["antecedent_candidate_ids"] == [rows[0]["chunk_id"]]
    assert support["antecedent_returned"]["status"] == "full"
    assert support["dependent_returned"]["status"] == "full"


def test_pair_internal_order_preserves_candidate_rank_not_chronological_order():
    hierarchy = _pair_fixture()
    rows = _rows(hierarchy, [1, 2, 0])
    actual, trace = pack_linked_parent_context(hierarchy, rows, "budget", top_k=2)
    assert [chunk.char_start for chunk in actual] == [hierarchy.parents[index].char_start for index in [1, 0]]
    assert trace["linked_selection"]["candidate_priority"] == [hierarchy.children[index].chunk_id for index in [1, 0, 2]]


def test_scores_and_rank_payloads_do_not_change_pairing_or_get_rewritten():
    hierarchy = _pair_fixture()
    rows = [{**row, "rank": 90 - index, "score": "unused-score"}
            for index, row in enumerate(_rows(hierarchy, [0, 2, 1]))]
    selected, trace = pack_linked_parent_context(hierarchy, rows, "budget")
    basic, _ = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 2, 1]), "budget")
    assert selected == basic
    assert trace["linked_selection"]["initial_candidates"] == rows


@pytest.mark.parametrize("indices", [[1, 2], [0, 2], []])
def test_missing_candidate_endpoint_and_empty_pool_are_exact_baseline(indices):
    hierarchy = _pair_fixture()
    rows = _rows(hierarchy, indices)
    actual, trace = pack_linked_parent_context(hierarchy, rows, "budget", top_k=2, max_chars=70)
    expected, expected_trace = pack_parent_context(hierarchy, rows, "budget", top_k=2, max_chars=70)
    assert actual == expected
    assert _baseline_trace(trace) == expected_trace
    assert trace["linked_selection"]["applied"] is False
    assert trace["linked_selection"]["candidate_priority"] == [row["chunk_id"] for row in rows]


def test_same_parent_dependency_keeps_original_packer_and_provenance_order():
    hierarchy = _hierarchy(["A: The budget excludes shipping.\n", "B: That needs approval.\n",
                            "C: The launch is Friday.\n"], groups=[0, 0, 1])
    rows = _rows(hierarchy, [1, 2, 0, 1])
    actual, trace = pack_linked_parent_context(hierarchy, rows, "budget")
    expected, expected_trace = pack_parent_context(hierarchy, rows, "budget")
    assert actual == expected
    assert _baseline_trace(trace) == expected_trace
    assert trace["linked_selection"]["linked_pairs"] == []


@pytest.mark.parametrize("middle", ["A: The revised budget excludes tax.\n", "B: Yeah.\n"])
def test_same_parent_candidate_or_ack_chain_candidate_cannot_replace_antecedent_hit(middle):
    if "Yeah" in middle:
        lines = ["A: The budget excludes shipping.\n", middle, "C: That needs approval.\n"]
        candidates = [1, 2]
    else:
        lines = [middle, "A: The budget excludes shipping.\n", "C: That needs approval.\n"]
        candidates = [0, 2]
    hierarchy = _hierarchy(lines, groups=[0, 0, 1])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, candidates), "budget")
    selection = trace["linked_selection"]
    assert selection["linked_pairs"] == []
    assert selection["rejected_links"][0]["rejected_reason"] == "antecedent_span_has_no_original_candidate"


def test_link_cannot_jump_an_intervening_canonical_parent():
    hierarchy = _hierarchy(["A: The budget excludes shipping.\n", "B: Yeah.\n", "C: That needs approval.\n"])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1, 2]), "budget")
    selection = trace["linked_selection"]
    assert selection["linked_pairs"] == []
    assert selection["rejected_links"][0]["rejected_reason"] == "antecedent_not_in_immediate_previous_parent"


def test_antecedent_must_be_wholly_contained_in_immediate_previous_parent():
    hierarchy = _hierarchy(["A: The budget excludes ", "shipping.\n", "B: That needs approval.\n"])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1, 2]), "budget")
    assert trace["linked_selection"]["linked_pairs"] == []
    assert trace["linked_selection"]["rejected_links"][0]["rejected_reason"] == "antecedent_not_in_immediate_previous_parent"


def test_duplicate_candidate_ids_and_edges_do_not_gain_priority_or_extra_pairs():
    hierarchy = _hierarchy(["A: Does the budget exclude shipping?\n", "B: Yes.\n", "C: That needs approval.\n"], groups=[0, 1, 1])
    rows = _rows(hierarchy, [0, 1, 0, 2, 2])
    actual, trace = pack_linked_parent_context(hierarchy, rows, "budget")
    selection = trace["linked_selection"]
    assert len(selection["linked_pairs"]) == 1
    assert len(selection["linked_pairs"][0]["supports"]) == 2
    assert [row["rank"] for row in selection["original_candidate_ranks"]] == [1, 2, 3]
    assert selection["candidate_count"] == 5
    assert selection["distinct_candidate_count"] == 3
    assert len(selection["candidate_priority"]) == 5
    assert selection["candidate_priority"] == [hierarchy.children[index].chunk_id for index in [0, 0, 1, 2, 2]]
    assert len(actual) == 2


def test_overlapping_edges_form_disjoint_pair_instead_of_transitive_chain():
    hierarchy = _hierarchy(["A: The budget excludes shipping.\n", "B: That needs approval.\n", "C: It needs a signature.\n"])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [1, 2, 0]), "budget")
    selection = trace["linked_selection"]
    assert selection["groups"] == [[hierarchy.parents[1].chunk_id, hierarchy.parents[2].chunk_id], [hierarchy.parents[0].chunk_id]]
    assert len(selection["linked_pairs"]) == 1
    assert selection["linked_pairs"][0]["antecedent_parent_id"] == hierarchy.parents[1].chunk_id
    rejected = selection["rejected_links"][0]
    assert rejected["rejected_reason"] == "parent_already_paired"
    assert rejected["conflicting_parent_ids"] == [hierarchy.parents[1].chunk_id]


def test_existing_pair_without_parent_priority_change_is_exact_baseline():
    hierarchy = _hierarchy(["A: The launch is Friday.\n", "A: The budget excludes shipping.\n",
                            "B: That needs approval.\n"], groups=[0, 0, 1])
    rows = _rows(hierarchy, [1, 2, 0])
    actual, trace = pack_linked_parent_context(hierarchy, rows, "approval")
    expected, expected_trace = pack_parent_context(hierarchy, rows, "approval")
    assert actual == expected
    assert _baseline_trace(trace) == expected_trace
    assert trace["linked_selection"]["applied"] is True
    assert trace["linked_selection"]["priority_changed"] is False
    assert trace["linked_selection"]["candidate_priority"] != [row["chunk_id"] for row in rows]


def test_two_disjoint_pairs_are_sorted_by_best_original_rank():
    hierarchy = _hierarchy(["A: The budget excludes shipping.\n", "B: That needs approval.\n",
                            "C: The launch is Friday.\n", "D: It needs a signature.\n"])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [2, 0, 1, 3]), "budget")
    assert trace["linked_selection"]["groups"] == [[hierarchy.parents[index].chunk_id for index in group] for group in [[2, 3], [0, 1]]]
    assert len(trace["linked_selection"]["linked_pairs"]) == 2


@pytest.mark.parametrize("fence", ["explicit_topic", "observed_time_gap"])
def test_source_topic_and_observed_time_guards_prevent_linking(fence):
    lines = ["A: The budget excludes shipping.\n", "B: That needs approval.\n"]
    boundary, end = len(lines[0]), len("".join(lines))
    annotations = ([TranscriptSegment(char_start=0, char_end=boundary, topic="Budget"),
                    TranscriptSegment(char_start=boundary, char_end=end, topic="Release")]
                   if fence == "explicit_topic" else
                   [TranscriptSegment(char_start=0, char_end=boundary, timestamp_start=0, timestamp_end=10),
                    TranscriptSegment(char_start=boundary, char_end=end, timestamp_start=100, timestamp_end=110)])
    hierarchy = _hierarchy(lines, annotations=annotations)
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1]), "budget")
    assert trace["linked_selection"]["linked_pairs"] == []


def test_missing_observed_end_is_unknown_and_does_not_invent_silence():
    lines = ["A: The budget excludes shipping.\n", "B: That needs approval.\n"]
    boundary, end = len(lines[0]), len("".join(lines))
    hierarchy = _hierarchy(lines, annotations=[
        TranscriptSegment(char_start=0, char_end=boundary, timestamp_start=0),
        TranscriptSegment(char_start=boundary, char_end=end, timestamp_start=200)])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1]), "budget")
    assert trace["linked_selection"]["linked_pairs"][0]["supports"][0]["timestamp_status"] == "unknown_no_silence_inferred"


def test_explicit_new_topic_cue_does_not_create_pair():
    hierarchy = _hierarchy(["A: The budget excludes shipping.\n", "B: So let's move to the next topic.\n"])
    _, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1]), "budget")
    assert trace["linked_selection"]["linked_pairs"] == []


@pytest.mark.parametrize("top_k,max_chars,expected_status", [(1, 6000, "absent"), (2, 40, "partial"), (2, 6000, "full")])
def test_source_coverage_reports_actual_cropped_output_not_model_context(top_k, max_chars, expected_status):
    hierarchy = _pair_fixture()
    actual, trace = pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 2, 1]), "approval", top_k=top_k, max_chars=max_chars)
    assert len(actual) <= top_k
    assert sum(len(chunk.text) for chunk in actual) <= max_chars
    assert trace["context_chars"] == sum(len(chunk.text) for chunk in actual)
    for chunk in actual:
        assert chunk.text == hierarchy.transcript[chunk.char_start:chunk.char_end]
        assert "Source context" not in chunk.text
    support = trace["linked_selection"]["linked_pairs"][0]["supports"][0]
    assert support["antecedent_returned"]["status"] == "full"
    assert support["dependent_returned"]["status"] == expected_status
    assert support["dependent_returned"]["returned_source_chars"] == sum(high - low for low, high in support["dependent_returned"]["returned_spans"])


def test_unicode_crlf_metadata_source_and_candidate_objects_remain_unchanged():
    hierarchy = _hierarchy(["张三：预算包括服务。\r\n", "李四：所以需要审批。\r\n", "王五：周五发布。\r\n"])
    rows = _rows(hierarchy, [0, 2, 1])
    before, rows_before = deepcopy(hierarchy), deepcopy(rows)
    first = pack_linked_parent_context(hierarchy, rows, "审批", max_chars=20)
    second = pack_linked_parent_context(hierarchy, rows, "审批", max_chars=20)
    assert first == second
    assert hierarchy == before
    assert rows == rows_before
    for chunk in first[0]:
        assert chunk.text == hierarchy.transcript[chunk.char_start:chunk.char_end]
        assert hierarchy.transcript[chunk.char_start - 1:chunk.char_start + 1] != "\r\n"
        assert hierarchy.transcript[chunk.char_end - 1:chunk.char_end + 1] != "\r\n"


@pytest.mark.parametrize("fault", ["unknown_child", "foreign_candidate", "child_text", "parent_text", "parent_order", "child_parent", "metadata", "not_topic", "broad_parent"])
def test_rejects_non_authoritative_or_incompatible_input(fault):
    hierarchy = _pair_fixture()
    rows = _rows(hierarchy, [0, 2, 1])
    if fault == "unknown_child":
        rows[0]["chunk_id"] = "unknown"
    elif fault == "foreign_candidate":
        rows[0]["meeting_id"] = "foreign"
    elif fault == "child_text":
        hierarchy.children[0] = hierarchy.children[0].model_copy(update={"text": "invented"})
    elif fault == "parent_text":
        hierarchy.parents[0] = hierarchy.parents[0].model_copy(update={"text": "invented"})
    elif fault == "parent_order":
        hierarchy.parents.reverse()
    elif fault == "child_parent":
        hierarchy.children[0] = hierarchy.children[0].model_copy(update={"parent_id": hierarchy.parents[1].chunk_id})
    elif fault == "metadata":
        hierarchy.children[0] = hierarchy.children[0].model_copy(update={"speaker": "invented"})
    elif fault == "not_topic":
        hierarchy = replace(hierarchy, config=replace(hierarchy.config, parent_strategy="flat"))
    elif fault == "broad_parent":
        hierarchy = _hierarchy(["A: " + "detail " * 250 + ".\n", "B: That needs approval.\n"])
        rows = _rows(hierarchy, [0, 1])
    with pytest.raises(ValueError):
        pack_linked_parent_context(hierarchy, rows, "budget")


@pytest.mark.parametrize("limits", [{"top_k": 0}, {"top_k": 7}, {"top_k": True}, {"max_chars": 0}, {"max_chars": 6001}, {"max_chars": 10.5}])
def test_rejects_invalid_or_expanded_budget(limits):
    hierarchy = _pair_fixture()
    with pytest.raises(ValueError):
        pack_linked_parent_context(hierarchy, _rows(hierarchy, [0, 1]), "budget", **limits)
