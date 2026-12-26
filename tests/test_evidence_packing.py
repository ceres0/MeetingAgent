"""Source invariants and evidence-selection behavior without benchmark labels."""

import pytest

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.evidence_packing import pack_evidence_context
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.schemas import TranscriptSegment


def hierarchy(text, **kwargs):
    return build_hierarchy("meeting", text, config=ChunkingConfig(
        child_strategy="turn", max_child_chars=5000, max_parent_chars=10000, **kwargs))


def candidates(source, *speakers):
    return [{"chunk_id": child.chunk_id} for child in source.children
            if child.speaker in speakers]


def assert_source(source, evidence, *, max_chars=6000, top_k=6):
    assert len(evidence) <= top_k
    assert sum(len(chunk.text) for chunk in evidence) <= max_chars
    assert len({chunk.chunk_id for chunk in evidence}) == len(evidence)
    ordered = sorted(evidence, key=lambda chunk: chunk.char_start)
    assert all(left.char_end < right.char_start
               for left, right in zip(ordered, ordered[1:], strict=False))
    for chunk in evidence:
        assert chunk.text == source.transcript[chunk.char_start:chunk.char_end]
        assert chunk.char_end - chunk.char_start == len(chunk.text)
        assert source.transcript[max(0, chunk.char_start - 1):chunk.char_start + 1] != "\r\n"
        assert source.transcript[max(0, chunk.char_end - 1):chunk.char_end + 1] != "\r\n"
        assert all(chunk.char_start <= segment.char_start < segment.char_end <= chunk.char_end
                   for segment in chunk.segments)
    for unit in build_evidence_units(evidence):
        assert unit["quote"] == source.transcript[unit["char_start"]:unit["char_end"]]


def test_competing_long_parent_does_not_hide_a_distinct_question_aspect():
    source = hierarchy("Topic: engine\nAlice: Database kernel approved.\n"
                       + "Bob: " + "background discussion " * 65 + "\n"
                       + "Topic: deployment\nCarol: Deployment needs licensing and integration.\n"
                       + "Dana: Both are necessary before the product can ship.\n")
    rows = candidates(source, "Alice", "Carol")
    first_parent = next(parent for parent in source.parents if parent.topic == "engine")
    budget = len(first_parent.text) + 30
    evidence, diagnostic = pack_evidence_context(source, rows,
        "Database kernel and deployment licensing integration", max_chars=budget, temporal=False)
    text = "".join(chunk.text for chunk in evidence)
    assert "Database kernel approved" in text
    assert "Deployment needs licensing and integration" in text
    assert "Both are necessary" in text
    assert diagnostic["parent_group_count"] == 2
    assert_source(source, evidence, max_chars=budget)


def test_multiple_hits_in_one_parent_are_considered_before_cropping():
    source = hierarchy("Topic: release\nAlice: Release input requires keyboard.\n"
                       + "Bob: " + "Unrelated historical detail. " * 60 + "\n"
                       + "Carol: Release output requires screen.\n")
    rows = candidates(source, "Alice", "Carol")
    evidence, diagnostic = pack_evidence_context(source, rows, "release input output", max_chars=220)
    text = "".join(chunk.text for chunk in evidence)
    assert "input requires keyboard" in text
    assert "output requires screen" in text
    assert len(evidence) == 2
    assert {identifier for item in diagnostic["selected"] for identifier in item["source_chunk_ids"]} == {
        row["chunk_id"] for row in rows}
    assert_source(source, evidence, max_chars=220)


def test_complete_discussion_is_retained_when_its_context_fits():
    source = hierarchy("Topic: launch\nAlice: Can the provisional Thursday launch proceed?\n"
                       "Bob: Yes, that is approved because the accessibility checks passed.\n"
                       + "Carol: " + "The supporting review is recorded here. " * 15 + "\n")
    evidence, _ = pack_evidence_context(source, candidates(source, "Bob"), "Is launch approved?",
                                        max_chars=len(source.transcript))
    assert len(evidence) == 1
    assert evidence[0].text == source.transcript
    assert_source(source, evidence)


@pytest.mark.parametrize("policy", ["coalesced", "coverage"])
def test_overlapping_adjacent_windows_count_as_one_and_keep_all_speakers(policy):
    source = hierarchy("[00:10] Alice: Battery proposed.\r\n"
                       "[00:20] Bob: Battery cost accepted.\r\n"
                       "[00:30] Carol: Battery approved.\r\n",
                       parent_strategy="window", window_radius=1)
    evidence, diagnostic = pack_evidence_context(source, candidates(source, "Alice", "Bob", "Carol"),
                                                  "battery", top_k=1, policy=policy)
    assert len(evidence) == 1
    assert evidence[0].text == source.transcript
    assert evidence[0].speakers == ["Alice", "Bob", "Carol"]
    assert evidence[0].timestamp_start == 10
    assert evidence[0].topic is None
    assert diagnostic["source_chunk_count"] == 3
    assert_source(source, evidence, top_k=1)


def test_cross_topic_metadata_is_derived_from_the_full_source_partition():
    source = hierarchy("Topic: engine\nAlice: Engine approved.\nTopic: deploy\nBob: Deploy approved.\n")
    evidence, _ = pack_evidence_context(source, candidates(source, "Alice", "Bob"), "approved")
    assert len(evidence) == 1
    assert evidence[0].topic is None
    assert {segment.topic for segment in evidence[0].segments} == {"engine", "deploy"}
    assert evidence[0].speakers == ["Alice", "Bob"]
    assert_source(source, evidence)


@pytest.mark.parametrize("policy", ["coalesced", "coverage"])
def test_overlong_hit_crlf_crop_remains_a_verbatim_source_span(policy):
    source = hierarchy("Topic: release\r\nAlice: " + "Background " * 50
                       + "release approved\r\n")
    evidence, _ = pack_evidence_context(source, candidates(source, "Alice"), "release approved",
                                        max_chars=73, policy=policy)
    assert "release approved" in "".join(chunk.text for chunk in evidence)
    assert_source(source, evidence, max_chars=73)


def test_filtered_candidates_can_expand_local_qa_but_cannot_add_other_topic_anchors():
    source = hierarchy("Topic: battery\nAlice: Can we approve the battery?\nBob: Yes, approved.\n"
                       "Topic: lunch\nAlice: Lunch approved.\n")
    rows = candidates(source, "Bob")
    evidence, diagnostic = pack_evidence_context(source, rows, "What did Bob approve?")
    assert "Can we approve the battery" in evidence[0].text
    assert "Lunch" not in evidence[0].text
    assert diagnostic["selected"][0]["source_chunk_ids"] == [rows[0]["chunk_id"]]
    assert_source(source, evidence)


def test_temporal_reserve_uses_relevant_supplied_candidates_not_unrelated_tail():
    source = hierarchy("Topic: early\nAlice: Launch planned for Thursday.\n"
                       "Topic: revision\nBob: Launch moved to Friday.\n"
                       "Topic: travel\nCarol: The train leaves at six.\n"
                       "Topic: excluded\nDana: Launch cancelled later.\n")
    rows = candidates(source, "Alice", "Bob", "Carol")
    evidence, diagnostic = pack_evidence_context(source, rows, "What is the final launch plan?")
    by_id = {child.chunk_id: child for child in source.children}
    assert [by_id[key].speaker for key in diagnostic["temporal_anchor_ids"]] == ["Bob", "Alice"]
    assert "Launch cancelled later" not in "".join(chunk.text for chunk in evidence)
    assert "Launch moved to Friday" in "".join(chunk.text for chunk in evidence)
    _, disabled = pack_evidence_context(source, rows, "What is the final launch plan?", temporal=False)
    assert disabled["temporal_anchor_ids"] == []
    assert not disabled["temporal_intent"]


def test_empty_candidates_and_zero_budgets_are_empty_without_relaxing_validation():
    source = hierarchy("Alice: Approved launch.")
    rows = candidates(source, "Alice")
    for options in ({"top_k": 0}, {"max_chars": 0}, {"max_chars": 1}, {"max_chars": 2}):
        evidence, diagnostic = pack_evidence_context(source, rows, "launch", **options)
        assert evidence == []
        assert diagnostic["context_chars"] == 0
    assert pack_evidence_context(source, [], "launch")[0] == []
    with pytest.raises(ValueError, match="authoritative"):
        pack_evidence_context(source, [{"chunk_id": "missing"}], "launch", max_chars=0)


@pytest.mark.parametrize("kwargs", [{"top_k": -1}, {"max_chars": True}, {"max_chars": 1.5},
                                    {"policy": "unknown"}, {"aspects": [""]}])
def test_invalid_options_fail_closed(kwargs):
    source = hierarchy("Alice: Approved launch.")
    with pytest.raises(ValueError):
        pack_evidence_context(source, candidates(source, "Alice"), "launch", **kwargs)


def test_foreign_meetings_or_forged_source_coordinates_fail_closed():
    source = hierarchy("Alice: Approved launch.")
    rows = candidates(source, "Alice")
    with pytest.raises(ValueError, match="scoped"):
        pack_evidence_context(source, [{**rows[0], "meeting_id": "foreign"}], "launch")
    source.parents[0] = source.parents[0].model_copy(update={"meeting_id": "foreign"})
    with pytest.raises(ValueError, match="scoped"):
        pack_evidence_context(source, rows, "launch")
    source = hierarchy("Alice: Approved launch.")
    source.children[0] = source.children[0].model_copy(update={"text": "Forged source"})
    with pytest.raises(ValueError, match="authoritative"):
        pack_evidence_context(source, rows, "launch")


def test_overlapping_metadata_is_not_copied_from_a_stale_parent_summary():
    text = "Battery proposed.\nBattery approved.\n"
    cut = text.index("Battery approved")
    source = build_hierarchy("meeting", text, segments=[
        TranscriptSegment(char_start=0, char_end=cut, speaker="Alice", timestamp_start=2),
        TranscriptSegment(char_start=cut, char_end=len(text), speaker="Bob", timestamp_start=8),
    ], config=ChunkingConfig(child_strategy="turn", parent_strategy="window"))
    source.parents[0] = source.parents[0].model_copy(update={"speaker": "Wrong", "speakers": ["Wrong"]})
    evidence, _ = pack_evidence_context(source, candidates(source, "Alice", "Bob"), "battery")
    assert evidence[0].speakers == ["Alice", "Bob"]
    assert "Wrong" not in evidence[0].speakers
    assert_source(source, evidence)
