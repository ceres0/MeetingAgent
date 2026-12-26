"""Source chapter envelopes and independently refined paragraph contracts."""

from dataclasses import replace

import pytest

from meeting_agent.refined_semantic_chunking import (
    RefinedSemanticChunkingConfig,
    build_refined_semantic_hierarchy,
)
from meeting_agent.schemas import TranscriptSegment
from meeting_agent.source_topic_chunking import (
    SOURCE_REFINED_VERSION,
    build_source_refined_hierarchy,
)


class TopicEmbedder:
    def embed(self, texts):
        return [[text.lower().count("budget"), text.lower().count("deploy"), .001] for text in texts]


def assert_source_contract(hierarchy, source, config):
    assert "".join(c.text for c in hierarchy.children) == source
    assert "".join(p.text for p in hierarchy.parents) == source
    parents = {p.chunk_id: p for p in hierarchy.parents}
    for chunk in hierarchy.children + hierarchy.parents:
        assert chunk.text == source[chunk.char_start:chunk.char_end]
        assert chunk.chunking_version == SOURCE_REFINED_VERSION
        assert all(chunk.char_start <= s.char_start < s.char_end <= chunk.char_end for s in chunk.segments)
    for child in hierarchy.children:
        parent = parents[child.parent_id]
        assert parent.char_start <= child.char_start < child.char_end <= parent.char_end
        assert len(child.text) <= config.max_child_chars
    assert all(len(p.text) <= config.max_parent_chars for p in hierarchy.parents)
    assert hierarchy.diagnostics["children_crossing_parent_boundaries"] == 0


def test_coarse_single_topic_splits_at_a_semantic_change_inside_one_turn():
    source = ("Alice: " + "The budget needs approval after the budget review has been completed by the project team. " * 7
              + "Deployment testing needs deployment approval before the software ships to our customers. " * 7)
    segments = [TranscriptSegment(char_start=0, char_end=len(source), topic="source-chapter", speaker="Alice", timestamp_start=5., timestamp_end=100.)]
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    coarse = build_refined_semantic_hierarchy("m", source, config=config, segments=segments, embedder=TopicEmbedder())
    assert len(coarse.parents) == 1
    refined = build_source_refined_hierarchy("m", source, config=config, segments=segments, embedder=TopicEmbedder())
    assert len(refined.parents) == 2
    assert refined.parents[1].char_start == source.index("Deployment testing")
    assert all(c.topic == "source-chapter" and c.speaker == "Alice" for c in refined.children + refined.parents)
    # A source segment's observed time bounds remain its observed bounds; no
    # interpolation manufactures a narrower time for a subspan.
    assert all(c.timestamp_start == 5 and c.timestamp_end == 100 for c in refined.children)
    assert_source_contract(refined, source, config)


def test_never_merge_across_explicit_topics_even_when_tiny_or_repeated():
    source = "Alice: Budget.\r\nBob: Budget.\r\nAlice: Budget."
    first, second = source.index("Bob:"), source.rindex("Alice:")
    edges = [0, first, second, len(source)]
    segments = [TranscriptSegment(char_start=a, char_end=b, topic=topic)
                for (a, b), topic in zip(zip(edges, edges[1:], strict=False), ("one", "two", "one"), strict=True)]
    config = RefinedSemanticChunkingConfig(parent_boundary_penalty=100)
    hierarchy = build_source_refined_hierarchy("m", source, config=config, segments=segments)
    assert [(p.char_start, p.char_end, p.topic) for p in hierarchy.parents] == [(0, first, "one"), (first, second, "two"), (second, len(source), "one")]
    assert_source_contract(hierarchy, source, config)


def test_caps_and_final_parent_turn_intersections_never_orphan_children():
    source = "Alice: " + "longword " * 150
    segments = [TranscriptSegment(char_start=0, char_end=len(source), topic="long")]
    config = RefinedSemanticChunkingConfig(max_parent_chars=120, min_parent_chars=30,
        target_parent_chars=90, minimum_edge_segment_chars=10, max_child_chars=90)
    hierarchy = build_source_refined_hierarchy("m", source, config=config, segments=segments)
    assert len(hierarchy.parents) > 2
    assert hierarchy.diagnostics["parent_atomic_cap_splits"] > 0
    assert_source_contract(hierarchy, source, config)


def test_child_configuration_cannot_change_source_parent_edges_and_ids_are_stable():
    source = "Alice: " + "The budget is ready for review. " * 25 + "Deployment will start after testing. " * 25
    segment = TranscriptSegment(char_start=0, char_end=len(source), topic="chapter")
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    arguments = {"meeting_id": "m", "transcript": source, "segments": [segment], "embedder": TopicEmbedder()}
    first = build_source_refined_hierarchy(config=config, **arguments)
    repeat = build_source_refined_hierarchy(config=config, **arguments)
    assert first.children == repeat.children and first.parents == repeat.parents
    assert all(c.chunk_id.startswith("c_sr31_") for c in first.children)
    assert all(p.chunk_id.startswith("p_sr31_") for p in first.parents)
    changed = build_source_refined_hierarchy(config=replace(config, child_strategy="turn", max_child_chars=150), **arguments)
    assert first.parents == changed.parents
    assert_source_contract(changed, source, changed.config)


def test_metadata_boundaries_inside_a_line_use_exact_source_coordinates():
    source = "Alice: Budget approved. Deployment is ready."
    cut = source.index("Deployment")
    segments = [TranscriptSegment(char_start=0, char_end=cut, speaker="Alice", topic="budget", timestamp_start=1, timestamp_end=7),
                TranscriptSegment(char_start=cut, char_end=len(source), speaker="Alice", topic="delivery", timestamp_start=8, timestamp_end=14)]
    config = RefinedSemanticChunkingConfig()
    hierarchy = build_source_refined_hierarchy("m", source, config=config, segments=segments)
    assert [(p.char_start, p.char_end, p.topic) for p in hierarchy.parents] == [(0, cut, "budget"), (cut, len(source), "delivery")]
    assert [c.timestamp_start for c in hierarchy.children] == [1, 8]
    assert [c.timestamp_end for c in hierarchy.children] == [7, 14]
    assert_source_contract(hierarchy, source, config)


def test_requires_embedding_and_topic_return_policy_without_fallback():
    with pytest.raises(ValueError, match="no lexical fallback"):
        build_source_refined_hierarchy("m", "Alice: Source.", segments=[], config=RefinedSemanticChunkingConfig(semantic_backend="embedding"))
    with pytest.raises(ValueError, match="topic parents"):
        build_source_refined_hierarchy("m", "Alice: Source.", segments=[], config=RefinedSemanticChunkingConfig(parent_strategy="window"))
