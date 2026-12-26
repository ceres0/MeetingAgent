"""Opt-in return selection preserves source, model input and retrieval ranks."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from meeting_agent.chunking import ChunkHierarchy, _chunk, _structure
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import RetrievalFilters, TranscriptSegment


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    import os

    for name in os.environ:
        if name.startswith("AGENT_"):
            monkeypatch.delenv(name)


def settings(**changes):
    return Settings(**(dict(
        _env_file=None, model_reranker="fused20", reranker_input="child",
        budget_parent_passages=True, chunking_engine="v31", retrieval_fallback=False,
        retrieval_mode="hybrid", context_packing="parent",
    ) | changes))


def source():
    lines = ["[00:00:00] Alice: The budget excludes shipping.\r\n",
             "[00:00:03] Bob: That requires approval.\r\n",
             "[00:00:06] Cara: The launch date is Friday.\r\n"]
    text, offset = "".join(lines), 0
    annotations = []
    for index, line in enumerate(lines):
        annotations.append(TranscriptSegment(
            char_start=offset, char_end=offset + len(line), topic="Launch",
            timestamp_start=index * 3, timestamp_end=index * 3 + 2,
        ))
        offset += len(line)
    _, segments = _structure(text, annotations)
    parents, children, offset = [], [], 0
    for index, line in enumerate(lines):
        parent = _chunk("meeting", text, offset, offset + len(line), index, segments, "p")
        child = _chunk("meeting", text, offset, offset + len(line), index, segments, "c")
        parents.append(parent)
        children.append(child.model_copy(update={"parent_id": parent.chunk_id}))
        offset += len(line)
    return ChunkHierarchy(children, parents, {}, text, RefinedSemanticChunkingConfig())


def test_linked_selection_defaults_off_and_environment_alias_is_explicit(monkeypatch):
    assert Settings(_env_file=None).linked_parent_selection is False
    assert settings().linked_parent_selection is False
    assert settings(linked_parent_selection=True).linked_parent_selection is True
    monkeypatch.setenv("AGENT_LINKED_PARENT_SELECTION", "true")
    assert settings().linked_parent_selection is True
    assert settings(linked_parent_selection=False).linked_parent_selection is False


@pytest.mark.parametrize("changes", [
    {"model_reranker": "none"}, {"model_reranker": "route_union"},
    {"reranker_input": "context"}, {"reranker_input": "parent"},
    {"reranker_input": "within_chain"}, {"reranker_input": "cross_chain"},
    {"query_aspect_recall": True}, {"aspect_coverage_selection": True},
    {"budget_parent_passages": False}, {"retrieval_structure": "legacy"},
    {"retrieval_pipeline": "aspect"}, {"context_packing": "coverage"},
    {"context_packing": "budget_crop"}, {"child_search_context": True},
    {"parent_dependency_overlap": True}, {"source_topic_refinement": True},
    {"dependency_protect_cut": True}, {"dependency_return_expansion": True},
    {"retrieval_candidates": 40}, {"standard_route_candidates": 40},
    {"max_context_chars": 8000}, {"retrieval_fallback": True},
])
def test_linked_selection_rejects_mixed_experiments(changes):
    with pytest.raises(ValueError):
        settings(linked_parent_selection=True, **changes)


def _synthetic_ports(monkeypatch, hierarchy):
    """Exercise the real service path, without a model or vector server."""
    def ranking(chunks, *args):
        return [{"chunk_id": chunk.chunk_id, "rank": index + 1, "score": 1.0}
                for index, chunk in enumerate(chunks)]

    monkeypatch.setattr("meeting_agent.hybrid_retrieval.lexical_ranking", ranking)
    calls, model_calls = [], []

    def search(workspace, meeting, chunks, query, **kwargs):
        calls.append((workspace, meeting, query, kwargs))
        assert chunks is hierarchy.children
        return ranking(filter_chunks(chunks, kwargs.get("filters")))

    score_by_text = {child.text: value for child, value in zip(hierarchy.children, [3.0, 1.0, 2.0], strict=True)}

    def score(question, texts):
        model_calls.append((question, list(texts)))
        return [{"score": score_by_text[text], "pair_tokens": 20} for text in texts]

    return SimpleNamespace(search=search), SimpleNamespace(
        fingerprint="synthetic-linked-selection-contract", score=score,
    ), calls, model_calls


def test_service_changes_only_return_priority_and_disabled_restores_baseline(monkeypatch):
    from meeting_agent import linked_parent_selection

    hierarchy = source()
    before = deepcopy(hierarchy)
    index, scorer, index_calls, model_calls = _synthetic_ports(monkeypatch, hierarchy)
    packer = linked_parent_selection.pack_linked_parent_context
    dispatches = []

    def linked(*args, **kwargs):
        dispatches.append((deepcopy(args[1]), kwargs))
        return packer(*args, **kwargs)

    monkeypatch.setattr(linked_parent_selection, "pack_linked_parent_context", linked)
    runs = []
    for enabled in (False, True, False):
        service = RetrievalService(settings(linked_parent_selection=enabled), index=index, reranker=scorer)
        evidence, trace = service.retrieve_hierarchy("workspace", "meeting", hierarchy, "What needs approval?", [], mode="hybrid")
        runs.append((evidence, trace))
        assert hierarchy == before
        assert trace["model_reranking"]["input_granularity"] == "original_child_text"
        assert all(item.text == hierarchy.transcript[item.char_start:item.char_end] for item in evidence)
        assert sum(len(item.text) for item in evidence) <= 6000
        assert len(evidence) <= 6
        for item in evidence:
            original = next(parent for parent in hierarchy.parents if parent.chunk_id == item.chunk_id)
            assert item == original

    baseline, changed, restored = runs
    assert changed[1]["candidate_ranks"] == baseline[1]["candidate_ranks"] == restored[1]["candidate_ranks"]
    assert changed[1]["query_routes"] == baseline[1]["query_routes"] == restored[1]["query_routes"]
    assert baseline[0] == restored[0]
    assert baseline[1]["selected"] == restored[1]["selected"]
    assert "linked_selection" not in baseline[1] and "linked_selection" not in restored[1]
    assert changed[1]["linked_selection"]["priority_changed"] is True
    assert [chunk.char_start for chunk in baseline[0]] == [hierarchy.parents[i].char_start for i in (0, 2, 1)]
    assert changed[0] == hierarchy.parents
    assert changed[1]["linked_selection"]["initial_candidates"] == baseline[1]["candidate_ranks"]
    assert len(dispatches) == 1
    assert dispatches[0] == (baseline[1]["candidate_ranks"], {"top_k": 6, "max_chars": 6000})
    expected, trace = pack_parent_context(hierarchy, baseline[1]["candidate_ranks"], "What needs approval?")
    assert expected == baseline[0] and trace["selected"] == baseline[1]["selected"]
    assert model_calls[0] == model_calls[1] == model_calls[2]
    assert index_calls == [("workspace", "meeting", "What needs approval?", {"limit": 20, "exact": True})] * 3


def test_filtered_service_never_adds_a_non_candidate_link_endpoint(monkeypatch):
    hierarchy = source()
    before = deepcopy(hierarchy)
    index, scorer, _, model_calls = _synthetic_ports(monkeypatch, hierarchy)
    filters = RetrievalFilters(speaker="Bob")
    service = RetrievalService(settings(linked_parent_selection=True), index=index, reranker=scorer)
    evidence, trace = service.retrieve_hierarchy(
        "workspace", "meeting", hierarchy, "What needs approval?", [], mode="hybrid", filters=filters,
    )
    assert trace["candidate_ids"] == [hierarchy.children[1].chunk_id]
    assert evidence == [hierarchy.parents[1]]
    assert trace["linked_selection"]["applied"] is False
    assert trace["linked_selection"]["linked_pairs"] == []
    assert model_calls == [("What needs approval?", [hierarchy.children[1].text])]
    assert hierarchy == before
