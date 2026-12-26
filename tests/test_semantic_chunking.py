"""V3 contracts: source integrity, independent experimental axes and dialogue."""

from dataclasses import FrozenInstanceError, replace

import pytest

from meeting_agent.chunking import build_hierarchy
from meeting_agent.schemas import TranscriptSegment
from meeting_agent.semantic_chunking import (
    PARENT_CALIBRATION_CONFIGS,
    SEMANTIC_CHUNKING_VERSION,
    SemanticChunkingConfig,
    build_semantic_hierarchy,
)


class TopicEmbedder:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [[text.lower().count("budget"), text.lower().count("deploy"), 0.001]
                for text in texts]


def discussion():
    budget = "The budget proposal includes budget review and budget approval for all project spending next quarter. "
    deploy = "The deployment schedule includes deployment testing and deployment review before software launches. "
    return "Alice: " + budget * 6 + deploy * 6


def partition(chunks, source):
    assert "".join(chunk.text for chunk in chunks) == source
    cursor = 0
    for chunk in chunks:
        assert chunk.char_start == cursor
        assert chunk.char_end - chunk.char_start == len(chunk.text)
        assert chunk.text == source[chunk.char_start:chunk.char_end]
        assert chunk.chunking_version == SEMANTIC_CHUNKING_VERSION
        assert all(chunk.char_start <= segment.char_start < segment.char_end <= chunk.char_end
                   for segment in chunk.segments)
        cursor = chunk.char_end
    assert cursor == len(source)


def test_single_continuous_monologue_can_have_two_semantic_parents():
    source = discussion()
    hierarchy = build_semantic_hierarchy(
        "meeting", source, config=SemanticChunkingConfig(semantic_backend="embedding"),
        embedder=TopicEmbedder(),
    )
    partition(hierarchy.children, source)
    partition(hierarchy.parents, source)
    assert hierarchy.diagnostics["turn_count"] == 1
    assert len(hierarchy.parents) == 2
    assert hierarchy.parents[1].char_start == source.index("The deployment")
    assert all(child.speaker == "Alice" for child in hierarchy.children)
    assert hierarchy.diagnostics["children_crossing_parent_boundaries"] == 0


@pytest.mark.parametrize("policy", ["flat", "window", "topic"])
def test_return_policy_cannot_change_child_identity_or_search_metadata(policy):
    source = discussion() + "\nBob: Yes.\nCarol: Deployment approved."
    base = SemanticChunkingConfig(semantic_backend="embedding")
    expected = build_semantic_hierarchy("m", source, config=base, embedder=TopicEmbedder())
    actual = build_semantic_hierarchy("m", source, config=replace(base, parent_strategy=policy),
                                      embedder=TopicEmbedder())
    assert [chunk.model_dump(exclude={"parent_id"}) for chunk in actual.children] == [
        chunk.model_dump(exclude={"parent_id"}) for chunk in expected.children
    ]
    assert actual.diagnostics["canonical_topic_spans"] == expected.diagnostics["canonical_topic_spans"]


def test_child_parameters_cannot_change_canonical_topic_parents():
    source = discussion()
    base = SemanticChunkingConfig(semantic_backend="embedding")
    expected = build_semantic_hierarchy("m", source, config=base, embedder=TopicEmbedder())
    configs = [replace(base, child_strategy="turn"),
               replace(base, child_similarity_threshold=0.99, min_child_chars=25, max_child_chars=200)]
    for config in configs:
        actual = build_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
        assert actual.parents == expected.parents
        assert actual.diagnostics["canonical_topic_spans"] == expected.diagnostics["canonical_topic_spans"]
        assert all(any(parent.char_start <= child.char_start < child.char_end <= parent.char_end
                       for parent in actual.parents) for child in actual.children)


@pytest.mark.parametrize("suffix", [
    "Bob: Yes, the deployment was approved.",
    "Bob: Therefore the deployment must be delayed.",
    "Bob: Actually, deployment costs exclude the budget review.",
    "Bob: This is the deployment requirement.",
])
def test_short_dependency_is_not_isolated_at_semantic_change(suffix):
    source = "Alice: " + "The budget needs budget review. " * 5 + suffix
    # This is a separate turn and sentence boundary even without a newline.
    source = source.replace("Bob:", "\nBob:")
    config = SemanticChunkingConfig(semantic_backend="embedding", min_parent_chars=20,
                                    target_parent_chars=200, max_parent_chars=2000,
                                    context_unit_chars=100, parent_cohesion_weight=8)
    hierarchy = build_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    position = source.index("Bob:")
    previous_sentence = source.rfind("The budget", 0, position)
    assert any(parent.char_start <= previous_sentence and parent.char_end == len(source)
               for parent in hierarchy.parents)
    assert hierarchy.diagnostics["protected_dialogue_boundary_count"] > 0


def test_question_and_reply_stay_together_even_with_different_topic_vocabulary():
    source = ("Alice: " + "We reviewed the budget and approved the budget. " * 5
              + "What should we do next?\nBob: Start deployment testing tomorrow.\n"
              + "Carol: " + "Deployment testing and deployment scheduling are ready. " * 5)
    config = SemanticChunkingConfig(semantic_backend="embedding", min_parent_chars=50,
                                    target_parent_chars=300, max_parent_chars=2000,
                                    context_unit_chars=100, parent_cohesion_weight=8)
    hierarchy = build_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    question = source.index("What should")
    reply_end = source.index("Carol:")
    assert any(parent.char_start <= question and parent.char_end >= reply_end for parent in hierarchy.parents)


def test_explicit_topics_override_semantic_disagreement_and_dependency_rules():
    source = "Topic: Review\n" + discussion() + "\nTopic: Decision\nBob: Therefore deployment starts."
    config = SemanticChunkingConfig(semantic_backend="embedding", parent_cohesion_weight=100)
    hierarchy = build_semantic_hierarchy("m", source, config=config, embedder=TopicEmbedder())
    assert [parent.topic for parent in hierarchy.parents] == ["Review", "Decision"]
    assert hierarchy.diagnostics["inferred_topic_boundaries"] == 0
    assert hierarchy.diagnostics["explicit_topic_boundaries"] == 1
    partition(hierarchy.parents, source)


def test_annotation_offsets_and_timestamps_survive_topic_aligned_turns():
    source = "[00:00:10] Alice: Budget approved.\r\nMore budget details.\r\nBob: Deployment ready."
    split = source.index("More budget")
    segments = [TranscriptSegment(char_start=0, char_end=split, topic="Review"),
                TranscriptSegment(char_start=split, char_end=len(source), topic="Decision")]
    hierarchy = build_semantic_hierarchy("m", source, segments=segments,
                                        config=SemanticChunkingConfig(child_strategy="turn"))
    partition(hierarchy.children, source)
    assert [parent.topic for parent in hierarchy.parents] == ["Review", "Decision"]
    assert hierarchy.children[0].timestamp_start == 10
    assert hierarchy.children[1].speaker == "Alice"
    assert hierarchy.children[1].line_start == 2
    assert hierarchy.children[-1].timestamp_start is None
    assert hierarchy.children[-1].speaker == "Bob"


@pytest.mark.parametrize("policy", ["flat", "window", "topic"])
def test_safety_cap_never_strands_a_child_and_preserves_every_character(policy):
    source = "Alice: " + "未结束的句子" * 120
    config = SemanticChunkingConfig(parent_strategy=policy, min_parent_chars=40,
                                    target_parent_chars=80, max_parent_chars=100,
                                    min_child_chars=20, max_child_chars=900)
    hierarchy = build_semantic_hierarchy("m", source, config=config)
    partition(hierarchy.children, source)
    assert all(len(parent.text) <= 100 for parent in hierarchy.parents)
    assert all(any(parent.char_start <= child.char_start < child.char_end <= parent.char_end
                   for parent in hierarchy.parents) for child in hierarchy.children)
    assert hierarchy.diagnostics["parent_atomic_cap_splits"] > 0
    assert hierarchy.diagnostics["parent_minimum_relaxed_regions"] == 1
    assert build_semantic_hierarchy("m", source, config=config) == hierarchy


def test_explicit_region_cap_clips_turn_children_before_mapping():
    source = "Topic: Only\nAlice: " + "Budget sentence. " * 30
    config = SemanticChunkingConfig(child_strategy="turn", min_parent_chars=20,
                                    target_parent_chars=60, max_parent_chars=100)
    hierarchy = build_semantic_hierarchy("m", source, config=config)
    partition(hierarchy.children, source)
    partition(hierarchy.parents, source)
    assert hierarchy.diagnostics["parent_cap_splits"] > 0
    assert all(child.parent_id is not None for child in hierarchy.children)
    assert hierarchy.diagnostics["children_crossing_parent_boundaries"] == 0


def test_context_embeddings_batch_short_sentences_and_cache_duplicate_bodies():
    source = "Alice: " + "Budget. " * 100 + "Deployment. " * 100
    embedder = TopicEmbedder()
    hierarchy = build_semantic_hierarchy("m", source,
                                        config=SemanticChunkingConfig(semantic_backend="embedding"),
                                        embedder=embedder)
    submitted = [text for batch in embedder.calls for text in batch]
    assert len(submitted) == len(set(submitted))
    assert len(submitted) < 20
    assert hierarchy.diagnostics["context_unit_count"] < 20
    assert len(hierarchy.parents) >= 2


def test_v3_ids_are_deterministic_and_do_not_alias_historical_v2_ids():
    source = "Alice: A short turn."
    old = build_hierarchy("m", source)
    new = build_semantic_hierarchy("m", source)
    assert old.children[0].text == new.children[0].text
    assert old.children[0].chunk_id != new.children[0].chunk_id
    assert build_semantic_hierarchy("m", source) == new


def test_empty_source_and_required_embedding_fail_without_silent_fallback():
    hierarchy = build_semantic_hierarchy("m", "")
    assert hierarchy.children == hierarchy.parents == []
    with pytest.raises(ValueError, match="requires an embedder"):
        build_semantic_hierarchy("m", "Alice: Hi.", config=SemanticChunkingConfig(semantic_backend="embedding"))


@pytest.mark.parametrize("changes", [
    {"min_parent_chars": 0}, {"target_parent_chars": 7000},
    {"min_child_chars": 1000}, {"parent_cohesion_weight": float("nan")},
    {"parent_boundary_penalty": -1}, {"child_similarity_threshold": True},
    {"context_unit_chars": False}, {"parent_strategy": "unknown"},
])
def test_configuration_rejects_invalid_values(changes):
    with pytest.raises(ValueError):
        SemanticChunkingConfig(**changes)


def test_prespecified_parent_calibration_configs_are_frozen_and_change_one_axis():
    assert len(PARENT_CALIBRATION_CONFIGS) == 5
    baseline = PARENT_CALIBRATION_CONFIGS["balanced"]
    with pytest.raises(FrozenInstanceError):
        baseline.max_parent_chars = 2
    for name, config in PARENT_CALIBRATION_CONFIGS.items():
        if name == "balanced":
            continue
        differences = [field for field in config.__dataclass_fields__
                       if getattr(config, field) != getattr(baseline, field)]
        assert len(differences) == 1
        assert differences[0].startswith(("parent_", "target_parent_"))
