"""Source reconstruction and composed search/return context integration contracts."""

from dataclasses import replace

import pytest

from meeting_agent.chunk_context import ContextSpan, enrich_child_context, render_child_search_text
from meeting_agent.chunk_transforms import apply_dependency_overlap, semantic_hierarchy_from_chunks
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, _chunk
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import RetrievalFilters, TranscriptSegment
from meeting_agent.semantic_chunking import SemanticChunkingConfig


def annotated_source():
    texts = ["Alice: Is the annual price approved?\n", "Bob: Yes.\n",
             "Carol: It excludes extra support.\n", "Dan: Shipping will begin Monday.\n"]
    source = "".join(texts)
    segments = []
    offset = 0
    for index, text in enumerate(texts):
        segments.append(TranscriptSegment(char_start=offset, char_end=offset + len(text),
            speaker=["Alice", "Bob", "Carol", "Dan"][index], topic="pricing",
            timestamp_start=index * 10, timestamp_end=index * 10 + 5))
        offset += len(text)
    return source, segments


def canonical_hierarchy(*, cap=6000, explicit_topics=False):
    source, segments = annotated_source()
    cut = segments[2].char_start
    if explicit_topics:
        segments = [segment.model_copy(update={"topic": "launch"}) if index >= 2 else segment
                    for index, segment in enumerate(segments)]
    parents = [_chunk("meeting", source, start, end, index, segments, "p")
               for index, (start, end) in enumerate([(0, cut), (cut, len(source))])]
    children = [_chunk("meeting", source, segment.char_start, segment.char_end, index, segments, "c")
                for index, segment in enumerate(segments)]
    children = [child.model_copy(update={"parent_id": parents[0 if index < 2 else 1].chunk_id})
                for index, child in enumerate(children)]
    config = ChunkingConfig(max_parent_chars=cap)
    return ChunkHierarchy(children, parents, {}, source, config)


def assert_source_and_mapping(hierarchy):
    parent_by_id = {parent.chunk_id: parent for parent in hierarchy.parents}
    assert len(parent_by_id) == len(hierarchy.parents)
    assert "".join(child.text for child in hierarchy.children) == hierarchy.transcript
    for child in hierarchy.children:
        parent = parent_by_id[child.parent_id]
        assert parent.char_start <= child.char_start < child.char_end <= parent.char_end
        assert child.text == hierarchy.transcript[child.char_start:child.char_end]
    for parent in hierarchy.parents:
        assert parent.text == hierarchy.transcript[parent.char_start:parent.char_end]
        assert len(parent.text) <= hierarchy.config.max_parent_chars
        for segment in parent.segments:
            assert parent.char_start <= segment.char_start < segment.char_end <= parent.char_end


@pytest.mark.parametrize("config", [SemanticChunkingConfig(), RefinedSemanticChunkingConfig()])
def test_reconstruction_ignores_search_text_and_accepts_shuffled_source_partition(config):
    hierarchy = canonical_hierarchy()
    enriched, _ = enrich_child_context(hierarchy)
    assert enriched.children[1].search_text != enriched.children[1].text
    expected = semantic_hierarchy_from_chunks(hierarchy.children, config=config)
    actual = semantic_hierarchy_from_chunks(list(reversed(enriched.children)), config=config)
    assert actual.transcript == hierarchy.transcript
    assert actual.children == expected.children
    assert actual.parents == expected.parents
    assert actual.children[1].timestamp_start == 10
    assert actual.children[1].speaker == "Bob"
    assert all(child.search_text is None for child in actual.children)
    assert_source_and_mapping(actual)


@pytest.mark.parametrize("damage", ["mixed_meeting", "missing_prefix", "gap", "overlap", "wrong_length"])
def test_reconstruction_rejects_unscoped_or_incomplete_partition(damage):
    chunks = canonical_hierarchy().children
    if damage == "mixed_meeting":
        chunks[1] = chunks[1].model_copy(update={"meeting_id": "other"})
    elif damage == "missing_prefix":
        chunks = chunks[1:]
    elif damage == "gap":
        chunks = [chunks[0], *chunks[2:]]
    elif damage == "overlap":
        chunks.insert(1, chunks[0])
    else:
        chunks[1] = chunks[1].model_copy(update={"text": "a forged longer source"})
    with pytest.raises(ValueError, match="complete scoped source partition"):
        semantic_hierarchy_from_chunks(chunks, config=RefinedSemanticChunkingConfig())


@pytest.mark.parametrize("config", [SemanticChunkingConfig(),
    RefinedSemanticChunkingConfig(parent_strategy="flat"),
    RefinedSemanticChunkingConfig(parent_strategy="window")])
def test_source_refinement_requires_refined_engine_and_topic_parents(config):
    with pytest.raises(ValueError, match="v3.1|topic parents"):
        semantic_hierarchy_from_chunks(canonical_hierarchy().children, config=config, refine_source_topics=True)


def test_source_refinement_retains_explicit_topics_and_turn_metadata():
    hierarchy = canonical_hierarchy(explicit_topics=True)
    refined = semantic_hierarchy_from_chunks(hierarchy.children,
        config=RefinedSemanticChunkingConfig(), refine_source_topics=True)
    cut = hierarchy.children[2].char_start
    assert [(parent.char_start, parent.char_end, parent.topic) for parent in refined.parents] == [
        (0, cut, "pricing"), (cut, len(hierarchy.transcript), "launch")]
    assert [(child.speaker, child.timestamp_start, child.timestamp_end, child.topic)
            for child in refined.children] == [(child.speaker, child.timestamp_start,
            child.timestamp_end, child.topic) for child in hierarchy.children]
    assert_source_and_mapping(refined)


def test_composed_context_and_overlap_preserve_child_identity_filters_and_valid_parent_mapping():
    original = canonical_hierarchy()
    enriched, context_diagnostics = enrich_child_context(original)
    result, diagnostics = apply_dependency_overlap(enriched)
    assert context_diagnostics["enriched_children"] == 1
    assert diagnostics["expanded_parent_count"] == 1
    assert diagnostics["added_source_characters"] > 0
    assert [child.model_dump(exclude={"parent_id"}) for child in result.children] == [
        child.model_dump(exclude={"parent_id"}) for child in enriched.children]
    assert [child.chunk_id for child in result.children] == [child.chunk_id for child in original.children]
    for filters in [RetrievalFilters(speaker="Alice"), RetrievalFilters(speaker="Bob"),
                    RetrievalFilters(timestamp_end=5), RetrievalFilters(topic="pricing")]:
        assert [child.chunk_id for child in filter_chunks(result.children, filters)] == [
            child.chunk_id for child in filter_chunks(original.children, filters)]
    for old_parent, view, record in zip(original.parents, result.parents, diagnostics["views"], strict=True):
        assert record["canonical_parent_id"] == old_parent.chunk_id
        assert record["canonical_span"] == [old_parent.char_start, old_parent.char_end]
        assert record["return_parent_id"] == view.chunk_id
        assert record["return_span"] == [view.char_start, view.char_end]
    assert enriched.parents == original.parents
    assert_source_and_mapping(result)


def test_overlap_respects_hard_parent_cap_without_truncating_dependency():
    original = canonical_hierarchy()
    cap = max(len(parent.text) for parent in original.parents)
    hierarchy = replace(original, config=ChunkingConfig(max_parent_chars=cap))
    result, diagnostics = apply_dependency_overlap(hierarchy)
    assert diagnostics["skipped_for_parent_cap"] == 1
    assert diagnostics["expanded_parent_count"] == 0
    assert result.parents == hierarchy.parents
    assert result.children == hierarchy.children
    assert_source_and_mapping(result)


def test_overlap_never_crosses_explicit_topic_boundary():
    hierarchy = canonical_hierarchy(explicit_topics=True)
    result, diagnostics = apply_dependency_overlap(hierarchy)
    assert diagnostics["expanded_parent_count"] == 0
    assert result.parents == hierarchy.parents
    assert result.children == hierarchy.children


def test_overlap_blocked_by_repeated_source_heading():
    source = "Topic: Budget\nAlice: Approved?\nTopic: Budget\nBob: Yes.\n"
    cut = source.index("Topic: Budget", 1)
    parents = [_chunk("meeting", source, start, end, index, [], "p")
               for index, (start, end) in enumerate([(0, cut), (cut, len(source))])]
    children = [parent.model_copy(update={"chunk_id": f"c-{index}", "parent_id": parent.chunk_id})
                for index, parent in enumerate(parents)]
    hierarchy = ChunkHierarchy(children, parents, {}, source, ChunkingConfig())
    result, diagnostics = apply_dependency_overlap(hierarchy)
    assert diagnostics["expanded_parent_count"] == 0
    assert result.parents == parents


@pytest.mark.parametrize("damage", ["missing_parent", "gap", "forged_text"])
def test_overlap_requires_an_authoritative_complete_canonical_partition(damage):
    hierarchy = canonical_hierarchy()
    parents = hierarchy.parents.copy()
    if damage == "missing_parent":
        parents = parents[:-1]
    elif damage == "gap":
        parents[1] = parents[1].model_copy(update={"char_start": parents[1].char_start + 1})
    else:
        parents[0] = parents[0].model_copy(update={"text": "forged"})
    with pytest.raises(ValueError, match="canonical|source partition"):
        apply_dependency_overlap(replace(hierarchy, parents=parents))


@pytest.mark.parametrize("budget", [-1, True, 0.5])
def test_overlap_rejects_invalid_budget(budget):
    with pytest.raises(ValueError, match="nonnegative"):
        apply_dependency_overlap(canonical_hierarchy(), max_context_chars=budget)


def test_zero_budget_disables_overlap_and_keeps_source_ids():
    hierarchy = canonical_hierarchy()
    result, diagnostics = apply_dependency_overlap(hierarchy, max_context_chars=0)
    assert result.children == hierarchy.children
    assert result.parents == hierarchy.parents
    assert diagnostics["expanded_parent_count"] == 0


@pytest.mark.parametrize("spans", [[], [ContextSpan(0, 35, "question")]])
def test_source_renderer_rejects_child_body_that_is_not_authoritative(spans):
    hierarchy = canonical_hierarchy()
    forged = hierarchy.children[1].model_copy(update={"text": "Bob: Invented approval."})
    with pytest.raises(ValueError, match="source"):
        render_child_search_text(forged, hierarchy.transcript, spans)


@pytest.mark.parametrize("bounds", [(-1, 8), (0, 99999), (8, 4)])
def test_source_renderer_rejects_invalid_context_intervals(bounds):
    hierarchy = canonical_hierarchy()
    with pytest.raises(ValueError, match="source|span|context"):
        render_child_search_text(hierarchy.children[1], hierarchy.transcript,
                                 [ContextSpan(*bounds, "question")])
