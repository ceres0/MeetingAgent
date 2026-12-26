"""Source contracts and semantic boundary behavior for the independent v3.1 arm."""

from dataclasses import replace

import pytest

from meeting_agent.chunking import _sentence_spans, _structure
from meeting_agent.refined_semantic_chunking import (
    PARENT_REFINEMENT_CONFIGS,
    REFINED_CHUNKING_VERSION,
    RefinedSemanticChunkingConfig,
    build_refined_semantic_hierarchy,
)
from meeting_agent.schemas import TranscriptSegment
from meeting_agent.semantic_chunking import build_semantic_hierarchy


class TopicEmbedder:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [[text.lower().count("budget"), text.lower().count("deploy"), 0.001]
                for text in texts]


class ConstantEmbedder(TopicEmbedder):
    def embed(self, texts):
        self.calls.append(list(texts))
        return [[1.0, 0.0] for text in texts]


def discussion():
    return ("Alice: " + "The budget needs approval after the budget review has been completed by the project team. " * 7
            + "Deployment testing needs deployment approval before the software ships to our customers. " * 7)


def assert_partition(chunks, source):
    assert "".join(chunk.text for chunk in chunks) == source
    cursor = 0
    for chunk in chunks:
        assert chunk.char_start == cursor
        assert chunk.char_end - chunk.char_start == len(chunk.text)
        assert chunk.chunking_version == REFINED_CHUNKING_VERSION
        assert chunk.text == source[chunk.char_start:chunk.char_end]
        assert all(chunk.char_start <= segment.char_start < segment.char_end <= chunk.char_end
                   for segment in chunk.segments)
        cursor = chunk.char_end
    assert cursor == len(source)


def test_single_topic_change_receives_one_peak_reward_and_two_parents():
    source = discussion()
    hierarchy = build_refined_semantic_hierarchy(
        "m", source, config=RefinedSemanticChunkingConfig(semantic_backend="embedding"),
        embedder=TopicEmbedder(),
    )
    assert len(hierarchy.parents) == 2
    assert hierarchy.parents[1].char_start == source.index("Deployment testing")
    assert hierarchy.diagnostics["selected_boundary_evidence"][0]["semantic_local_peak"]
    assert_partition(hierarchy.children, source)
    assert_partition(hierarchy.parents, source)


def test_fine_candidate_edges_survive_pooling_and_soft_discourse_dependencies():
    source = "Alice: Yes. So. A brief observation.\nBob: Why?\nCarol: Because it matters.\nDan: Okay."
    turns, _ = _structure(source, [])
    expected_atoms = sum(len(_sentence_spans(source, turn.start, turn.end)) for turn in turns)
    hierarchy = build_refined_semantic_hierarchy("m", source)
    assert hierarchy.diagnostics["fine_boundary_candidate_count"] == expected_atoms - 1
    assert hierarchy.diagnostics["soft_dependency_edge_count"] > 0


@pytest.mark.parametrize("policy", ["flat", "window", "topic"])
def test_children_keep_source_identity_across_return_policies(policy):
    source = discussion() + "\nBob: Yes."
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    expected = build_refined_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    actual = build_refined_semantic_hierarchy("m", source, config=replace(config, parent_strategy=policy),
                                              embedder=TopicEmbedder())
    assert [chunk.model_dump(exclude={"parent_id"}) for chunk in actual.children] == [
        chunk.model_dump(exclude={"parent_id"}) for chunk in expected.children
    ]
    assert actual.diagnostics["canonical_topic_spans"] == expected.diagnostics["canonical_topic_spans"]


def test_child_strategy_and_threshold_cannot_change_parent_partition():
    source = discussion()
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    semantic = build_refined_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    for variant in [replace(config, child_strategy="turn"),
                    replace(config, child_similarity_threshold=0.99, min_child_chars=30, max_child_chars=150)]:
        alternative = build_refined_semantic_hierarchy("m", source, config=variant, embedder=TopicEmbedder())
        assert alternative.parents == semantic.parents
        assert all(any(parent.char_start <= child.char_start < child.char_end <= parent.char_end
                       for parent in alternative.parents) for child in alternative.children)


def test_short_opening_can_end_at_explicit_generic_transition():
    source = ("Alice: Everyone is here and the camera is working. We are ready.\n"
              "Bob: Let's move on to the next topic. " + "The budget proposal is ready for review. " * 20)
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding", transition_weight=0.55)
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config, embedder=ConstantEmbedder())
    assert hierarchy.parents[0].char_end == source.index("Bob:")
    assert len(hierarchy.parents[0].text) < config.min_parent_chars


def test_transition_cue_can_override_ambiguous_but_or_so_dependency():
    source = ("Alice: " + "The budget proposal is ready for review. " * 20
              + "\nBob: But first we will discuss the next topic. " + "Deployment will start after testing. " * 10)
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding", transition_weight=0.55)
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config, embedder=ConstantEmbedder())
    assert any(parent.char_start == source.index("Bob:") for parent in hierarchy.parents)


def test_question_reply_is_softly_protected_without_transition_evidence():
    source = ("Alice: " + "The budget proposal is ready for review. " * 5
              + "Who approves deployment?\nBob: The delivery manager.\n"
              + "Carol: " + "Deployment will start after testing. " * 10)
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    question, reply_end = source.index("Who approves"), source.index("Carol:")
    assert any(parent.char_start <= question and parent.char_end >= reply_end for parent in hierarchy.parents)


def test_explicit_topics_override_all_inferred_signals():
    source = "Topic: Review\n" + discussion() + "\nTopic: End\nBob: Done."
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding", parent_cohesion_weight=100)
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    assert [parent.topic for parent in hierarchy.parents] == ["Review", "End"]
    assert hierarchy.diagnostics["inferred_topic_boundaries"] == 0
    assert hierarchy.diagnostics["fine_boundary_candidate_count"] == 0


def test_structured_spans_preserve_speaker_timestamps_and_exact_offsets():
    source = "[00:00:05] Alice: Review.\r\nMore details.\r\n[00:00:40] Bob: Deployment."
    split = source.index("More details")
    segments = [TranscriptSegment(char_start=0, char_end=split, topic="First"),
                TranscriptSegment(char_start=split, char_end=len(source), topic="Second")]
    hierarchy = build_refined_semantic_hierarchy("m", source, segments=segments)
    assert_partition(hierarchy.children, source)
    assert hierarchy.children[0].timestamp_start == 5
    assert hierarchy.children[1].speaker == "Alice"
    assert hierarchy.children[1].line_start == 2
    assert hierarchy.children[-1].timestamp_start == 40


@pytest.mark.parametrize("policy", ["flat", "window", "topic"])
def test_large_atomic_sentence_and_small_caps_never_orphan_children(policy):
    source = "Alice: " + "未结束的句子" * 100
    config = RefinedSemanticChunkingConfig(parent_strategy=policy, min_parent_chars=40,
                                           target_parent_chars=80, max_parent_chars=100)
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config)
    assert_partition(hierarchy.children, source)
    assert all(len(parent.text) <= 100 for parent in hierarchy.parents)
    assert all(any(parent.char_start <= child.char_start < child.char_end <= parent.char_end
                   for parent in hierarchy.parents) for child in hierarchy.children)
    assert hierarchy.diagnostics["parent_atomic_cap_splits"] > 0
    assert hierarchy.diagnostics["parent_minimum_relaxed_regions"] > 0


def test_atomic_embeddings_are_cached_and_filler_has_no_semantic_vector_mass():
    source = "Alice: " + "Budget. " * 100 + "\nBob: Okay.\nCarol: " + "Deployment. " * 100
    embedder = TopicEmbedder()
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding", child_strategy="turn")
    hierarchy = build_refined_semantic_hierarchy("m", source, config=config, embedder=embedder)
    embedded = [body for call in embedder.calls for body in call]
    assert len(embedded) == len(set(embedded))
    assert len(embedded) == 2
    assert "Okay." not in embedded
    assert "pooling" in hierarchy.diagnostics["semantic_backend_description"]


def test_refined_ids_do_not_alias_frozen_v3_ids():
    source = "Alice: A short turn."
    prior = build_semantic_hierarchy("m", source)
    current = build_refined_semantic_hierarchy("m", source)
    assert prior.children[0].text == current.children[0].text
    assert prior.children[0].chunk_id != current.children[0].chunk_id
    assert current == build_refined_semantic_hierarchy("m", source)


def test_empty_source_and_all_filler_have_valid_source_partitions():
    assert build_refined_semantic_hierarchy("m", "").children == []
    source = "Alice: Um.\nBob: Uh.\nCarol: Okay."
    hierarchy = build_refined_semantic_hierarchy("m", source,
                                                config=RefinedSemanticChunkingConfig(semantic_backend="embedding"),
                                                embedder=TopicEmbedder())
    assert_partition(hierarchy.children, source)
    assert_partition(hierarchy.parents, source)


def test_refined_embedding_backend_never_silently_falls_back():
    with pytest.raises(ValueError, match="requires an embedder"):
        build_refined_semantic_hierarchy("m", "Alice: Hi.", config=RefinedSemanticChunkingConfig(semantic_backend="embedding"))


@pytest.mark.parametrize("changes", [
    {"short_context_chars": 0}, {"long_context_chars": 200},
    {"transition_weight": float("nan")}, {"dependency_penalty": -1},
    {"minimum_edge_segment_chars": 200}, {"pause_weight": True},
])
def test_invalid_refined_configuration_fails(changes):
    with pytest.raises(ValueError):
        RefinedSemanticChunkingConfig(**changes)


def test_refined_presets_change_one_parameter_before_dev_selection():
    baseline = PARENT_REFINEMENT_CONFIGS["refined_balanced"]
    assert len(PARENT_REFINEMENT_CONFIGS) == 4
    for name, config in PARENT_REFINEMENT_CONFIGS.items():
        if name != "refined_balanced":
            assert sum(getattr(config, field) != getattr(baseline, field)
                       for field in config.__dataclass_fields__) == 1
