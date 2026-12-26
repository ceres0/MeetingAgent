"""Parent expansion changes source context while child matching stays exact."""

import pytest

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.hybrid_retrieval import RetrievalService, lexical_ranking
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.retrieval import chunk_transcript
from meeting_agent.schemas import RetrievalFilters, TranscriptSegment
from meeting_agent.vector_index import IndexNotReady


def assert_source_spans(transcript, evidence, max_chars, top_k):
    assert len(evidence) <= top_k
    assert sum(len(chunk.text) for chunk in evidence) <= max_chars
    for chunk in evidence:
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
        assert chunk.char_end - chunk.char_start == len(chunk.text)
        assert chunk.line_start >= 1
        assert chunk.line_end >= chunk.line_start
        assert transcript[chunk.char_start - 1:chunk.char_start + 1] != "\r\n"
        assert transcript[chunk.char_end - 1:chunk.char_end + 1] != "\r\n"
    ordered = sorted(evidence, key=lambda chunk: chunk.char_start)
    assert all(left.char_end <= right.char_start
               for left, right in zip(ordered, ordered[1:], strict=False))
    for unit in build_evidence_units(evidence):
        assert unit["quote"] == transcript[unit["char_start"]:unit["char_end"]]


def test_topic_context_preserves_noncontiguous_source_offsets_and_budget():
    transcript = "Topic: battery\r\nAlice: Rechargeable battery.\r\nTopic: costs\r\nBob: Low component costs.\r\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn"))
    candidates = [{"chunk_id": child.chunk_id} for child in hierarchy.children if child.speaker]
    evidence, diagnostics = pack_parent_context(hierarchy, candidates, "battery costs", top_k=2, max_chars=100)
    assert len(evidence) == 2
    assert_source_spans(transcript, evidence, 100, 2)
    assert diagnostics["context_chars"] == sum(len(chunk.text) for chunk in evidence)
    assert {chunk.topic for chunk in evidence} == {"battery", "costs"}


def test_small_context_crops_around_a_child_near_the_end_of_a_long_parent():
    transcript = "Topic: battery\n" + "Alice: Preliminary battery discussion.\n" * 15 + "Bob: Rechargeable battery approved.\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn"))
    child = next(child for child in hierarchy.children if child.speaker == "Bob")
    evidence, diagnostics = pack_parent_context(hierarchy, [{"chunk_id": child.chunk_id}],
                                                "battery approved", top_k=1, max_chars=80)
    assert len(evidence) == 1
    assert "Bob: Rechargeable battery approved." in evidence[0].text
    assert evidence[0].char_start > len(transcript) // 2
    assert diagnostics["cropped_context_count"] == 1
    assert_source_spans(transcript, evidence, 80, 1)


def test_a_child_longer_than_budget_keeps_query_bearing_source_text():
    transcript = "Topic: release\nAlice: " + "background detail " * 60 + "Launch approved Thursday.\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn", max_child_chars=2000))
    child = next(child for child in hierarchy.children if child.speaker == "Alice")
    evidence, _ = pack_parent_context(hierarchy, [{"chunk_id": child.chunk_id}], "Launch approved",
                                       top_k=1, max_chars=70)
    assert "Launch approved" in evidence[0].text
    assert_source_spans(transcript, evidence, 70, 1)


def test_overlapping_fixed_windows_are_deduplicated_without_losing_source():
    transcript = "Alice: Battery choice.\r\nBob: Battery cost.\r\nCarol: Battery approved.\r\n"
    hierarchy = build_hierarchy("m", transcript,
                                config=ChunkingConfig(child_strategy="turn", parent_strategy="window"))
    evidence, diagnostics = pack_parent_context(hierarchy,
        [{"chunk_id": child.chunk_id} for child in hierarchy.children], "battery", max_chars=200)
    assert_source_spans(transcript, evidence, 200, 6)
    assert "".join(chunk.text for chunk in sorted(evidence, key=lambda chunk: chunk.char_start)) == transcript
    assert diagnostics["context_chars"] == len(transcript)


def test_one_turn_child_returns_every_intersecting_parent_safety_piece():
    transcript = "Topic: budget\nAlice: " + "component budget remains unchanged " * 8 + ".\n"
    hierarchy = build_hierarchy("m", transcript,
                                config=ChunkingConfig(child_strategy="turn", max_child_chars=2000,
                                                       max_parent_chars=60))
    child = next(child for child in hierarchy.children if child.speaker == "Alice")
    expected = [parent for parent in hierarchy.parents
                if parent.char_start < child.char_end and parent.char_end > child.char_start]
    assert len(expected) > 1
    evidence, diagnostics = pack_parent_context(hierarchy, [{"chunk_id": child.chunk_id}],
                                                "component budget", top_k=20, max_chars=2000)
    assert [(chunk.char_start, chunk.char_end) for chunk in evidence] == [
        (parent.char_start, parent.char_end) for parent in expected]
    assert len(diagnostics["selected"]) == len(expected)
    assert_source_spans(transcript, evidence, 2000, 20)


def test_flat_and_topic_arms_have_identical_children_and_different_return_context():
    transcript = "Topic: battery\nAlice: Rechargeable battery proposed.\nBob: Battery approved.\n"
    flat = build_hierarchy("m", transcript,
                           config=ChunkingConfig(child_strategy="turn", parent_strategy="flat"))
    topic = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn", parent_strategy="topic"))
    assert [child.model_dump(exclude={"parent_id"}) for child in flat.children] == [
        child.model_dump(exclude={"parent_id"}) for child in topic.children]
    hit = next(child for child in flat.children if child.speaker == "Bob")
    flat_evidence, _ = pack_parent_context(flat, [{"chunk_id": hit.chunk_id}], "battery")
    topic_evidence, _ = pack_parent_context(topic, [{"chunk_id": hit.chunk_id}], "battery")
    assert flat_evidence == [hit]
    assert "Alice:" in topic_evidence[0].text
    assert "Alice:" not in flat_evidence[0].text


def test_parent_provenance_lists_all_ranked_hits_in_returned_span():
    transcript = "Topic: battery\nAlice: Rechargeable battery proposed.\nBob: Battery approved.\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn"))
    candidates = [{"chunk_id": child.chunk_id} for child in reversed(hierarchy.children)
                  if child.speaker]
    _, diagnostics = pack_parent_context(hierarchy, candidates, "battery", max_chars=100)
    assert len(diagnostics["selected"]) == 1
    selected = diagnostics["selected"][0]
    assert selected["source_chunk_ids"] == [row["chunk_id"] for row in candidates]
    assert selected["anchor_chunk_id"] == candidates[0]["chunk_id"]


class UnavailableIndex:
    def __init__(self):
        self.calls = []

    def search(self, workspace, meeting, chunks, query, *, limit, exact, filters=None):
        self.calls.append({"chunks": chunks, "filters": filters})
        raise IndexNotReady("backend unavailable")


@pytest.mark.parametrize("mode", ["bm25", "hybrid"])
def test_filters_constrain_child_hits_and_remain_applied_during_vector_fallback(tmp_path, mode):
    transcript = ("Topic: battery\n[00:10] Alice: Battery plan proposed.\n"
                  "[00:20] Bob: Battery plan approved.\n"
                  "Topic: cost\n[00:40] Alice: Battery cost approved.\n")
    chunks = chunk_transcript("m", transcript)
    index = UnavailableIndex()
    settings = Settings(_env_file=None, data_dir=tmp_path, provider="fake", retrieval_mode=mode,
                        child_chunking="turn", retrieval_fallback=True)
    assert settings.retrieval_structure == "parent_child"
    service = RetrievalService(settings, index=index)
    filters = RetrievalFilters(speaker="Bob", topic="battery", timestamp_start=20, timestamp_end=20)
    evidence, diagnostics = service.retrieve("workspace", "m", chunks, "battery approved", [], filters=filters)
    hierarchy = service.prepare_hierarchy("workspace", "m", chunks)
    matching = [child for child in hierarchy.children if child.speaker == "Bob"]
    assert diagnostics["candidate_ids"] == [child.chunk_id for child in matching]
    assert diagnostics["eligible_child_count"] == 1
    assert diagnostics["filters"] == filters.model_dump(exclude_none=True)
    assert len(evidence) == 1
    assert "Alice: Battery plan proposed." in evidence[0].text
    assert "Bob: Battery plan approved." in evidence[0].text
    assert "Battery cost" not in evidence[0].text
    assert diagnostics["fallback"] is (mode == "hybrid")
    if mode == "hybrid":
        assert index.calls[0]["filters"] == filters
        assert len(index.calls[0]["chunks"]) == len(hierarchy.children)
        assert diagnostics["actual_mode"] == "bm25"
    else:
        assert index.calls == []


def test_no_matching_child_does_not_query_vectors_or_return_parent_context(tmp_path):
    chunks = chunk_transcript("m", "Topic: battery\nAlice: Battery approved.\n")
    index = UnavailableIndex()
    service = RetrievalService(Settings(_env_file=None, data_dir=tmp_path, provider="fake",
                                        retrieval_mode="hybrid"), index=index)
    evidence, diagnostics = service.retrieve("workspace", "m", chunks, "battery approved", [],
                                             filters=RetrievalFilters(speaker="Bob"))
    assert evidence == []
    assert diagnostics["candidate_ids"] == []
    assert diagnostics["eligible_child_count"] == 0
    assert not diagnostics["fallback"]
    assert index.calls == []


def test_parent_packer_rejects_unknown_children_and_mixed_meetings():
    hierarchy = build_hierarchy("m", "Alice: Battery approved.")
    with pytest.raises(ValueError, match="authoritative"):
        pack_parent_context(hierarchy, [{"chunk_id": "unknown"}], "battery")
    hierarchy.parents[0] = hierarchy.parents[0].model_copy(update={"meeting_id": "foreign"})
    with pytest.raises(ValueError, match="scoped"):
        pack_parent_context(hierarchy, [{"chunk_id": hierarchy.children[0].chunk_id}], "battery")


def metadata_only_sources():
    transcript = "The launch is approved for Thursday."
    chunks = chunk_transcript("m", transcript)
    assert len(chunks) == 1
    return [chunks[0].model_copy(update={"segments": [
        TranscriptSegment(char_start=0, char_end=len(transcript), speaker="Alice", topic="Release"),
    ]})]


@pytest.mark.parametrize("question", ["What did Alice say?", "Alice说了什么？"])
@pytest.mark.parametrize("mode", ["bm25", "hybrid"])
def test_metadata_only_speaker_question_uses_explicit_structured_route(tmp_path, question, mode):
    chunks = metadata_only_sources()
    index = UnavailableIndex()
    service = RetrievalService(Settings(_env_file=None, data_dir=tmp_path, provider="fake",
                                        retrieval_mode=mode, retrieval_fallback=True), index=index)
    hierarchy = service.prepare_hierarchy("workspace", "m", chunks)
    original = [child.model_dump() for child in hierarchy.children]
    assert lexical_ranking(hierarchy.children, question) == []
    filters = RetrievalFilters(speaker="Alice")
    evidence, diagnostics = service.retrieve("workspace", "m", chunks, question, [], filters=filters)
    assert [chunk.text for chunk in evidence] == [chunks[0].text]
    assert diagnostics["candidate_ids"] == [child.chunk_id for child in hierarchy.children]
    assert diagnostics["candidate_ranks"] == [
        {"chunk_id": child.chunk_id, "rank": rank, "score": None}
        for rank, child in enumerate(hierarchy.children, start=1)]
    assert diagnostics["candidate_route"] == "structured_only"
    assert diagnostics["metadata_only_fallback"] is True
    assert diagnostics["filters"] == {"speaker": "Alice"}
    assert diagnostics["query_routes"] == [{"query": question, "weight": 1.0,
                                             "bm25_ids": [], "dense_ids": []}]
    assert diagnostics["fallback"] is (mode == "hybrid")
    if mode == "hybrid":
        assert diagnostics["fallback_reason"] == "IndexNotReady"
        assert diagnostics["requested_mode"] == "hybrid"
        assert diagnostics["actual_mode"] == "bm25"
        assert index.calls[0]["filters"] == filters
    else:
        assert index.calls == []
    assert [child.model_dump() for child in hierarchy.children] == original


@pytest.mark.parametrize("filters", [None, RetrievalFilters(), RetrievalFilters(speaker="Unknown")])
def test_structured_route_requires_a_nonempty_filter_with_known_matching_metadata(tmp_path, filters):
    chunks = metadata_only_sources()
    service = RetrievalService(Settings(_env_file=None, data_dir=tmp_path, provider="fake",
                                        retrieval_mode="bm25"))
    evidence, diagnostics = service.retrieve("workspace", "m", chunks, "What did Alice say?", [], filters=filters)
    assert evidence == []
    assert diagnostics["candidate_ids"] == []
    assert diagnostics["candidate_route"] == "bm25"
    assert diagnostics["metadata_only_fallback"] is False
    assert diagnostics["eligible_child_count"] == (0 if filters and filters.speaker else 1)


def test_structured_rescue_preserves_existing_unfiltered_keyword_ranking(tmp_path):
    chunks = metadata_only_sources()
    service = RetrievalService(Settings(_env_file=None, data_dir=tmp_path, provider="fake",
                                        retrieval_mode="bm25"))
    hierarchy = service.prepare_hierarchy("workspace", "m", chunks)
    expected_ids = [row["chunk_id"] for row in lexical_ranking(hierarchy.children, "launch approved")]
    assert expected_ids
    for filters in (None, RetrievalFilters(), RetrievalFilters(speaker="Alice")):
        evidence, diagnostics = service.retrieve("workspace", "m", chunks, "launch approved", [], filters=filters)
        assert evidence
        assert diagnostics["candidate_ids"] == expected_ids
        assert diagnostics["candidate_route"] == "bm25"
        assert diagnostics["metadata_only_fallback"] is False
        assert all(row["score"] is not None for row in diagnostics["candidate_ranks"])
