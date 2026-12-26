"""One return-budget rule, source containment, and matched retrieval inventories."""

from dataclasses import asdict

import pytest

from meeting_agent.budget_parent_chunking import (
    budget_config,
    budgetize_hierarchy,
    build_budgeted_source_hierarchy,
    matched_coarse_parent_view,
)
from meeting_agent.chunking_evaluation import _children_hash
from meeting_agent.refined_semantic_chunking import (
    RefinedSemanticChunkingConfig,
    build_refined_semantic_hierarchy,
)
from meeting_agent.schemas import TranscriptSegment
from meeting_agent.source_topic_chunking import build_source_refined_hierarchy


class ConstantEmbedder:
    def embed(self, texts):
        return [[1., 0.] for _ in texts]


def test_passage_sizes_derive_only_from_context_contract_and_weights_remain_frozen():
    original = RefinedSemanticChunkingConfig(semantic_backend="embedding", transition_weight=.55)
    derived = budget_config(original, 6000, 6)
    assert derived.target_parent_chars == 1000
    assert derived.max_parent_chars == 1500
    changed = {k for k, v in asdict(original).items() if asdict(derived)[k] != v}
    assert changed == {"target_parent_chars", "max_parent_chars"}
    assert budget_config(original, 3000, 6).max_parent_chars == 750


@pytest.mark.parametrize("budget,top_k", [(0, 6), (6000, 0), (True, 6), (4, 6)])
def test_invalid_budget_is_rejected(budget, top_k):
    with pytest.raises(ValueError):
        budget_config(RefinedSemanticChunkingConfig(), budget, top_k)


def test_budgeted_parents_and_matched_coarse_share_exact_children_and_never_cross_source_regions():
    first = "Alice: " + "The budget proposal needs a detailed review before the committee approves the proposal. " * 42
    source = first + "\nBob: " + "The delivery schedule needs a detailed review before the committee approves delivery. " * 28
    segments = [TranscriptSegment(char_start=0, char_end=len(first), speaker="Alice", topic="budget", timestamp_start=1, timestamp_end=100),
                TranscriptSegment(char_start=len(first), char_end=len(source), speaker="Bob", topic="delivery", timestamp_start=120, timestamp_end=200)]
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding", transition_weight=.55)
    coarse = build_source_refined_hierarchy("m", source, config=config, segments=segments, embedder=ConstantEmbedder())
    fine = build_budgeted_source_hierarchy("m", source, config=config, segments=segments,
        embedder=ConstantEmbedder(), coarse_hierarchy=coarse)
    matched = matched_coarse_parent_view(fine, coarse)
    assert len(fine.parents) > len(coarse.parents)
    assert max(len(p.text) for p in fine.parents) <= 1500
    assert fine.parents != matched.parents
    assert _children_hash(fine.children) == _children_hash(matched.children)
    assert [c.model_dump(exclude={"parent_id"}) for c in fine.children] == [c.model_dump(exclude={"parent_id"}) for c in matched.children]
    for hierarchy in (fine, matched):
        assert "".join(c.text for c in hierarchy.children) == source
        assert "".join(p.text for p in hierarchy.parents) == source
        parents = {p.chunk_id: p for p in hierarchy.parents}
        for child in hierarchy.children:
            assert child.text == source[child.char_start:child.char_end]
            parent = parents[child.parent_id]
            assert parent.char_start <= child.char_start < child.char_end <= parent.char_end
            assert child.topic in {"budget", "delivery"}
            assert child.timestamp_start in {1, 120} and child.timestamp_end in {100, 200}
    for parent in fine.parents:
        assert any(region.char_start <= parent.char_start < parent.char_end <= region.char_end for region in coarse.parents)
        assert not parent.char_start < len(first) < parent.char_end
    again = build_budgeted_source_hierarchy("m", source, config=config, segments=segments,
        embedder=ConstantEmbedder(), coarse_hierarchy=coarse)
    assert fine.children == again.children and fine.parents == again.parents


def test_supplied_coarse_hierarchy_cannot_change_source_metadata():
    source = "Alice: The budget is approved."
    config = RefinedSemanticChunkingConfig()
    original = [TranscriptSegment(char_start=0, char_end=len(source), topic="original")]
    coarse = build_source_refined_hierarchy("m", source, config=config, segments=original)
    changed = [TranscriptSegment(char_start=0, char_end=len(source), topic="changed")]
    with pytest.raises(ValueError, match="same exact source metadata"):
        build_budgeted_source_hierarchy("m", source, config=config, segments=changed, coarse_hierarchy=coarse)


def test_generic_budgetizer_accepts_unmarked_hierarchy_without_inventing_source_topics():
    source = "[00:00:05] Alice: " + "The budget needs review before it can be approved by the steering committee. " * 70
    config = RefinedSemanticChunkingConfig(semantic_backend="embedding")
    coarse = build_refined_semantic_hierarchy("m", source, config=config, embedder=ConstantEmbedder())
    fine, matched, diagnostics = budgetize_hierarchy(coarse, config=config, embedder=ConstantEmbedder())
    assert diagnostics["passage_config"]["target_parent_chars"] == 1000
    assert diagnostics["passage_config"]["max_parent_chars"] == 1500
    assert all(c.topic is None for c in fine.parents + fine.children)
    assert all(c.timestamp_start == 5 for c in fine.children)
    assert _children_hash(fine.children) == _children_hash(matched.children)
    assert matched.parents == coarse.parents
    assert "".join(c.text for c in fine.children) == source
    assert len(fine.parents) > len(coarse.parents)
