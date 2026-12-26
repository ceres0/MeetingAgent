"""Source integrity and controlled-variable checks for hierarchical chunking."""

from dataclasses import FrozenInstanceError, replace

import pytest

from meeting_agent.chunking import (
    ChunkingConfig,
    build_hierarchy,
    hierarchy_from_chunks,
    slice_chunk,
)
from meeting_agent.schemas import Chunk, TranscriptSegment


def _partition(chunks, transcript):
    assert "".join(chunk.text for chunk in chunks) == transcript
    cursor = 0
    for chunk in chunks:
        assert chunk.char_start == cursor
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
        assert chunk.line_start == transcript.count("\n", 0, chunk.char_start) + 1
        assert chunk.line_end == transcript.count("\n", 0, max(chunk.char_start, chunk.char_end - 1)) + 1
        cursor = chunk.char_end
    assert cursor == len(transcript)


def _search_identity(chunk):
    return chunk.model_dump(exclude={"parent_id"})


def test_turn_children_preserve_source_and_continuation_metadata():
    transcript = "[00:00:10] 张三：预算要再核对。\r\n张三：财务今天回复。\r\n补充一句。\r\n[00:00:20] 李四：收到。\r\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn", max_child_chars=16))
    _partition(hierarchy.children, transcript)
    assert all(len(child.text) <= 16 for child in hierarchy.children)
    change = transcript.index("[00:00:20]")
    for child in hierarchy.children:
        assert not child.char_start < change < child.char_end
        assert child.speaker == ("张三" if child.char_start < change else "李四")
        if child.char_start >= change:
            assert child.timestamp_start == 20
        assert child.segments
        assert all(child.char_start <= s.char_start < s.char_end <= child.char_end for s in child.segments)


def test_adjacent_same_speaker_lines_are_one_continuous_turn():
    transcript = "Alice: First sentence.\nAlice: Another sentence.\nA continuation.\nBob: Agreed.\nAlice: New turn."
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn"))
    assert [child.speaker for child in hierarchy.children] == ["Alice", "Bob", "Alice"]
    assert "A continuation" in hierarchy.children[0].text
    _partition(hierarchy.children, transcript)


def test_explicit_topic_headers_override_low_similarity_and_do_not_merge_recurrences():
    transcript = "议题：预算\n张三：钱由财务核对。\n李四：信息完全不同。\nChapter 2: Deployment\nAlice: Ship tomorrow.\n议题：预算\n张三：回来继续讨论预算。"
    config = ChunkingConfig(min_semantic_chars=1, similarity_threshold=1)
    hierarchy = build_hierarchy("m", transcript, config=config)
    assert [parent.topic for parent in hierarchy.parents] == ["预算", "Deployment", "预算"]
    assert hierarchy.diagnostics["inferred_topic_boundaries"] == 0
    assert hierarchy.diagnostics["explicit_topic_boundaries"] == 2
    _partition(hierarchy.children, transcript)
    _partition(hierarchy.parents, transcript)


def test_annotation_topics_and_timestamp_ranges_survive_continuations_and_rebuilding():
    transcript = "Alice: Budget discussion carries on.\nAlice: More budget details.\nBob: Deployment discussion."
    first_end = transcript.index("Alice: More")
    second_end = transcript.index("Bob:")
    segments = [
        TranscriptSegment(char_start=0, char_end=first_end, speaker="Alice", timestamp_start=10, timestamp_end=20, topic="Budget"),
        TranscriptSegment(char_start=first_end, char_end=second_end, speaker="Alice", timestamp_start=25, topic="Budget"),
        TranscriptSegment(char_start=second_end, char_end=len(transcript), speaker="Bob", timestamp_start=40, timestamp_end=50, topic="Deployment"),
    ]
    config = ChunkingConfig(child_strategy="turn", max_child_chars=15)
    hierarchy = build_hierarchy("m", transcript, config=config, segments=segments)
    rebuilt = hierarchy_from_chunks(hierarchy.children, config=config)
    assert rebuilt.children == hierarchy.children
    assert [parent.topic for parent in hierarchy.parents] == ["Budget", "Deployment"]
    for child in hierarchy.children:
        assert child.speaker in {"Alice", "Bob"}
        assert child.topic == ("Budget" if child.char_start < second_end else "Deployment")
    assert any(child.timestamp_start == 25 and child.timestamp_end is None for child in hierarchy.children)


def test_chapter_only_annotation_combines_with_parsed_speaker_metadata():
    transcript = "[00:00:01] Alice: Budget.\n[00:00:04] Bob: Agreed."
    segments = [TranscriptSegment(char_start=0, char_end=len(transcript), topic="Finance")]
    hierarchy = build_hierarchy("m", transcript, segments=segments)
    assert [child.speaker for child in hierarchy.children] == ["Alice", "Bob"]
    assert [child.timestamp_start for child in hierarchy.children] == [1, 4]
    assert all(child.topic == "Finance" for child in hierarchy.children)


def test_annotation_metadata_does_not_leak_beyond_its_absolute_span():
    transcript = "A line with no speaker.\nAnother line with no speaker."
    boundary = transcript.index("Another")
    segments = [TranscriptSegment(char_start=0, char_end=boundary, speaker="Alice", timestamp_start=10, timestamp_end=12, topic="Budget")]
    hierarchy = build_hierarchy("m", transcript, segments=segments)
    assert hierarchy.children[0].speaker == "Alice"
    assert hierarchy.children[1].speaker is None
    assert hierarchy.children[1].topic is None
    assert hierarchy.children[1].timestamp_start is None


def test_fresh_speaker_prefix_without_time_does_not_reuse_old_timestamp():
    transcript = "[00:00:10] Alice: Earlier.\nAlice: Undated."
    child = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn")).children[0]
    assert child.segments[0].timestamp_start == 10
    assert child.segments[-1].timestamp_start is None


def test_crlf_cap_and_unicode_line_offsets():
    transcript = "Alice: x\r\nBob: y\u2028Carol: z"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn", max_child_chars=9))
    assert "".join(child.text for child in hierarchy.children) == transcript
    for child in hierarchy.children:
        assert child.text == transcript[child.char_start:child.char_end]
        if child.char_start < transcript.index("Bob"):
            assert child.line_start == 1
        elif child.char_start < transcript.index("Carol"):
            assert child.line_start == 2
        else:
            assert child.line_start == 3
    carol = next(child for child in hierarchy.children if child.text.startswith("Carol"))
    assert slice_chunk(carol, carol.char_start + 1, carol.char_end).line_start == 3


def test_single_character_safety_cap_always_makes_progress():
    transcript = "A: x.\nB: y."
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(max_child_chars=1, max_parent_chars=1))
    _partition(hierarchy.children, transcript)
    _partition(hierarchy.parents, transcript)
    assert all(len(child.text) == 1 for child in hierarchy.children)


def test_topic_word_prefix_is_not_a_chapter_marker():
    hierarchy = build_hierarchy("m", "Topical: Ordinary speaker.\nBob: Yes.")
    assert hierarchy.children[0].speaker == "Topical"
    assert hierarchy.children[0].topic is None


class _TopicEmbedder:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(texts)
        return [[text.lower().count("budget"), text.lower().count("deploy"), 0.01] for text in texts]


def _discussion():
    budget = "The budget proposal includes budget review and budget approval for all project spending next quarter. "
    deploy = "The deployment schedule includes deployment testing and deployment review before software launches. "
    return f"Alice: {budget}{budget}{deploy}{deploy}\nBob: Yes.\nCarol: {deploy}"


def test_embedding_semantic_children_split_long_turn_at_topic_change():
    transcript = _discussion()
    embedder = _TopicEmbedder()
    config = ChunkingConfig(semantic_backend="embedding", min_semantic_chars=80)
    hierarchy = build_hierarchy("m", transcript, config=config, embedder=embedder)
    _partition(hierarchy.children, transcript)
    assert len([child for child in hierarchy.children if child.speaker == "Alice"]) == 2
    assert hierarchy.children[0].text.endswith("next quarter. ")
    assert hierarchy.children[1].text.startswith("The deployment")
    assert hierarchy.children[1].speaker == "Alice"
    assert embedder.calls
    assert hierarchy.diagnostics["semantic_backend_description"] == "embedding context cosine"


def test_parent_topics_independent_of_child_strategy_and_backchannel_not_isolated():
    budget = "The budget proposal includes budget review and budget approval for all project spending next quarter."
    deploy = "The deployment schedule includes deployment testing and deployment review before software launches."
    transcript = f"Alice: {budget}\nBob: Yes.\nCarol: {budget}\nDan: {deploy}\nEve: {deploy}"
    config = ChunkingConfig(semantic_backend="embedding", min_semantic_chars=80)
    semantic = build_hierarchy("m", transcript, config=config, embedder=_TopicEmbedder())
    turn = build_hierarchy("m", transcript, config=replace(config, child_strategy="turn"), embedder=_TopicEmbedder())
    assert [(p.char_start, p.char_end) for p in semantic.parents] == [(p.char_start, p.char_end) for p in turn.parents]
    assert len(semantic.parents) == 2
    assert "Bob: Yes." in semantic.parents[0].text
    assert semantic.parents[1].text.startswith("Dan:")
    _partition(semantic.parents, transcript)


def test_topic_inference_never_splits_a_continuous_turn_or_strands_a_child():
    transcript = _discussion()
    for child_strategy in ("turn", "semantic"):
        config = ChunkingConfig(child_strategy=child_strategy, semantic_backend="embedding", min_semantic_chars=80)
        hierarchy = build_hierarchy("m", transcript, config=config, embedder=_TopicEmbedder())
        first_turn_end = transcript.index("Bob:")
        assert not any(0 < parent.char_start < first_turn_end for parent in hierarchy.parents)
        assert all(any(parent.char_start <= child.char_start and child.char_end <= parent.char_end
                       for parent in hierarchy.parents) for child in hierarchy.children)
        assert hierarchy.diagnostics["children_crossing_parent_boundaries"] == 0


def test_long_multitopic_single_turn_stays_one_parent_without_a_safety_cap():
    transcript = _discussion().split("\nBob:", 1)[0]
    config = ChunkingConfig(semantic_backend="embedding", min_semantic_chars=80)
    hierarchy = build_hierarchy("m", transcript, config=config, embedder=_TopicEmbedder())
    assert len(hierarchy.children) == 2
    assert len(hierarchy.parents) == 1
    assert hierarchy.parents[0].text == transcript
    assert hierarchy.diagnostics["inferred_topic_boundaries"] == 0


@pytest.mark.parametrize("strategy", ["turn", "semantic"])
def test_return_strategy_and_overlap_never_change_child_search_identity(strategy):
    transcript = _discussion()
    config = ChunkingConfig(child_strategy=strategy, semantic_backend="embedding", min_semantic_chars=80)
    identities = []
    for parent_strategy, overlap in [("flat", 0), ("window", 0), ("topic", 0), ("topic", 1)]:
        hierarchy = build_hierarchy("m", transcript, config=replace(config, parent_strategy=parent_strategy, overlap_turns=overlap), embedder=_TopicEmbedder())
        identities.append([_search_identity(child) for child in hierarchy.children])
    assert all(identity == identities[0] for identity in identities)


def test_window_parents_cover_exact_neighbor_children():
    transcript = "Alice: One.\nBob: Two.\nCarol: Three.\nDan: Four."
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn", parent_strategy="window", window_radius=1))
    assert len(hierarchy.children) == len(hierarchy.parents) == 4
    for index, child in enumerate(hierarchy.children):
        parent = hierarchy.parents[index]
        assert child.parent_id == parent.chunk_id
        assert parent.char_start == hierarchy.children[max(0, index - 1)].char_start
        assert parent.char_end == hierarchy.children[min(3, index + 1)].char_end
        assert parent.text == transcript[parent.char_start:parent.char_end]


def test_parent_cap_is_transparent_and_independent_of_child_boundaries():
    transcript = "Topic: Budget\nAlice: " + "budget details " * 30 + "."
    config = ChunkingConfig(child_strategy="turn", max_child_chars=120, max_parent_chars=75)
    hierarchy = build_hierarchy("m", transcript, config=config)
    assert hierarchy.diagnostics["parent_cap_splits"] > 0
    assert hierarchy.diagnostics["children_crossing_parent_boundaries"] > 0
    assert all(len(parent.text) <= 75 for parent in hierarchy.parents)
    semantic = build_hierarchy("m", transcript, config=replace(config, child_strategy="semantic"))
    assert [(p.char_start, p.char_end) for p in semantic.parents] == [(p.char_start, p.char_end) for p in hierarchy.parents]
    _partition(hierarchy.children, transcript)
    _partition(hierarchy.parents, transcript)


def test_slice_uses_source_offsets_and_removes_outside_speaker_metadata():
    transcript = "Topic: Budget\n[00:00:01] Alice: First.\n[00:00:04] Bob: Second."
    parent = build_hierarchy("m", transcript).parents[0]
    start = transcript.index("[00:00:04]")
    cropped = slice_chunk(parent, start, len(transcript))
    assert cropped.text == transcript[start:]
    assert cropped.chunk_id != parent.chunk_id
    assert cropped.line_start == cropped.line_end == 3
    assert cropped.speaker == "Bob"
    assert cropped.speakers == ["Bob"]
    assert cropped.timestamp_start == 4
    assert cropped.topic == "Budget"
    assert cropped.segments[0].char_start == start
    assert slice_chunk(cropped, start, len(transcript)) is cropped


def test_partial_line_slice_keeps_line_coordinates():
    transcript = "Alice: First sentence. More text.\nBob: Second sentence."
    child = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn")).children[0]
    cropped = slice_chunk(child, transcript.index("More"), transcript.index("\n"))
    assert cropped.text == "More text."
    assert cropped.line_start == cropped.line_end == 1
    assert cropped.speaker == "Alice"


def test_lexical_backend_is_labelled_and_embedding_cannot_silently_fallback():
    hierarchy = build_hierarchy("m", "Alice: Example.")
    assert "heuristic" in hierarchy.diagnostics["semantic_backend_description"]
    with pytest.raises(ValueError, match="requires an embedder"):
        build_hierarchy("m", "Alice: Example.", config=ChunkingConfig(semantic_backend="embedding"))


@pytest.mark.parametrize("vector", [[], [0, 0], [float("nan"), 1], [True, 1]])
def test_invalid_embeddings_fail_explicitly(vector):
    class BrokenEmbedder:
        def embed(self, texts):
            return [vector for _ in texts]
    with pytest.raises(ValueError, match="embedding"):
        build_hierarchy("m", _discussion(), config=ChunkingConfig(semantic_backend="embedding"), embedder=BrokenEmbedder())


@pytest.mark.parametrize("kwargs", [
    {"child_strategy": "sentences"}, {"parent_strategy": "unknown"}, {"semantic_backend": "auto"},
    {"max_child_chars": 0}, {"max_parent_chars": -1}, {"window_radius": -1},
    {"min_semantic_chars": True}, {"overlap_turns": 1.5}, {"similarity_threshold": float("nan")},
    {"similarity_threshold": 1.1},
])
def test_invalid_configuration_rejected(kwargs):
    with pytest.raises(ValueError):
        ChunkingConfig(**kwargs)


def test_configuration_is_frozen():
    config = ChunkingConfig()
    with pytest.raises(FrozenInstanceError):
        config.child_strategy = "turn"


def test_rebuild_rejects_incomplete_or_cross_meeting_source():
    transcript = "Alice: First.\nBob: Second."
    chunks = build_hierarchy("m", transcript, config=ChunkingConfig(child_strategy="turn")).children
    with pytest.raises(ValueError, match="complete contiguous"):
        hierarchy_from_chunks(chunks[1:])
    with pytest.raises(ValueError, match="complete contiguous"):
        hierarchy_from_chunks([chunks[0], chunks[1].model_copy(update={"meeting_id": "another"})])
    legacy = [Chunk(chunk_id="old", meeting_id="m", ordinal=0, text=transcript,
                    char_start=0, char_end=len(transcript), line_start=1, line_end=2)]
    rebuilt = hierarchy_from_chunks(legacy, config=ChunkingConfig(child_strategy="turn"))
    assert [child.speaker for child in rebuilt.children] == ["Alice", "Bob"]


def test_out_of_range_segments_and_empty_input():
    with pytest.raises(ValueError, match="segments"):
        build_hierarchy("m", "Short.", segments=[TranscriptSegment(char_start=0, char_end=20)])
    hierarchy = build_hierarchy("m", "")
    assert hierarchy.children == hierarchy.parents == []
    assert hierarchy.transcript == ""
