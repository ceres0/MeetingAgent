"""Optional source-chain model inputs keep frozen candidates and source intact."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from meeting_agent.chunking import ChunkHierarchy, _chunk, _structure
from meeting_agent.config import Settings
from meeting_agent.cross_parent_context import build_model_contexts
from meeting_agent.model_reranking import rerank_source_pool
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig


def _source():
    lines = ["A: The processor remains in the receiver.\n", "B: Yeah, that's right.\n", "C: So it executes commands locally.\n"]
    text = "".join(lines)
    _, segments = _structure(text, [])
    parents = [_chunk("m", text, 0, len(lines[0]), 0, segments, "p"),
               _chunk("m", text, len(lines[0]), len(text), 1, segments, "p")]
    children, start = [], 0
    for index, line in enumerate(lines):
        child = _chunk("m", text, start, start + len(line), index, segments, "c")
        children.append(child.model_copy(update={"parent_id": parents[0 if index == 0 else 1].chunk_id}))
        start += len(line)
    return ChunkHierarchy(children, parents, {}, text, RefinedSemanticChunkingConfig())


def _scorer(scores=None):
    calls = []
    def score(query, texts):
        calls.append((query, texts))
        return [{"score": value, "pair_tokens": 10} for value in (scores or [1.0] * len(texts))]
    return SimpleNamespace(score=score, fingerprint="synthetic-source-context-test", calls=calls)


@pytest.mark.parametrize("mode,crosses", [("within_chain", False), ("cross_chain", True)])
def test_chain_mode_scores_exact_renderer_text_and_keeps_source_membership(mode, crosses):
    hierarchy = _source()
    candidates = [{"chunk_id": child.chunk_id, "rank": index + 1, "score": 1 / (index + 1)}
                  for index, child in enumerate(reversed(hierarchy.children))]
    before = deepcopy((hierarchy, candidates))
    scorer = _scorer()
    ranked, trace = rerank_source_pool(hierarchy, candidates, "Where?", scorer, input_mode=mode)
    contexts, diagnostics = build_model_contexts(hierarchy, allow_cross_parent=crosses)
    assert scorer.calls == [("Where?", [contexts[row["chunk_id"]]["text"] for row in candidates])]
    assert [row["chunk_id"] for row in ranked] == [row["chunk_id"] for row in candidates]
    assert trace["input_granularity"] == mode
    assert trace["source_context_diagnostics"] == diagnostics
    assert trace["input_source_contexts"][0]["crossed_parent_boundary"] is crosses
    assert trace["input_truncation"] is False
    assert (hierarchy, candidates) == before
    child = hierarchy.children[-1]
    expected = [(child.char_start, child.char_end)] + [
        (span["char_start"], span["char_end"]) for span in contexts[child.chunk_id]["source_spans"]]
    assert trace["input_source_spans"][0] == expected
    assert all("text" not in row for row in trace["input_source_contexts"])


def test_model_scores_and_original_order_break_ties_without_candidate_expansion():
    hierarchy = _source()
    candidates = [{"chunk_id": child.chunk_id, "rank": index + 1}
                  for index, child in enumerate(hierarchy.children)]
    scorer = _scorer([1.0, 2.0, 2.0])
    ranked, _ = rerank_source_pool(hierarchy, candidates, "Where?", scorer, input_mode="cross_chain", limit=2)
    assert [row["chunk_id"] for row in ranked] == [child.chunk_id for child in hierarchy.children[1:]]
    assert ranked[0]["initial_rank"] == 2


@pytest.mark.parametrize("mode", ["within_chain", "cross_chain"])
@pytest.mark.parametrize("fault", ["source_body", "metadata", "parent_mapping", "scope", "duplicate_candidates"])
def test_source_authority_failures_are_rejected_before_scoring(mode, fault):
    hierarchy = _source()
    child = hierarchy.children[-1]
    candidates = [{"chunk_id": child.chunk_id, "rank": 1}]
    if fault == "source_body":
        hierarchy.children[-1] = child.model_copy(update={"text": "fabricated body"})
    elif fault == "metadata":
        hierarchy.children[-1] = child.model_copy(update={"speaker": "fabricated speaker"})
    elif fault == "parent_mapping":
        hierarchy.children[-1] = child.model_copy(update={"parent_id": "unrelated parent"})
    elif fault == "scope":
        candidates[0]["meeting_id"] = "another meeting"
    else:
        candidates *= 2
    scorer = _scorer()
    with pytest.raises(ValueError):
        rerank_source_pool(hierarchy, candidates, "Where?", scorer, input_mode=mode)
    assert scorer.calls == []


@pytest.mark.parametrize("mode", ["child", "context", "parent"])
def test_existing_modes_keep_their_existing_trace_contract(mode):
    hierarchy = _source()
    child = hierarchy.children[-1]
    scorer = _scorer()
    _, trace = rerank_source_pool(hierarchy, [{"chunk_id": child.chunk_id}], "Where?", scorer, input_mode=mode)
    assert "source_context_diagnostics" not in trace
    assert "input_source_contexts" not in trace
    if mode == "child":
        assert scorer.calls[0][1] == [child.text]
        assert trace["input_granularity"] == "original_child_text"
    if mode == "parent":
        assert scorer.calls[0][1] == [hierarchy.parents[-1].text]


def _clean_environment(monkeypatch):
    import os
    for name in os.environ:
        if name.startswith("AGENT_"):
            monkeypatch.delenv(name)


@pytest.mark.parametrize("mode", ["within_chain", "cross_chain"])
def test_chain_configuration_is_opt_in_and_inherits_isolated_experiment_rules(monkeypatch, mode):
    _clean_environment(monkeypatch)
    assert Settings(_env_file=None).reranker_input == "child"
    assert Settings(_env_file=None).model_reranker == "none"
    kwargs = dict(_env_file=None, model_reranker="fused20", reranker_input=mode,
                  budget_parent_passages=True, chunking_engine="v31", retrieval_fallback=False)
    assert Settings(**kwargs).reranker_input == mode
    for changes in ({"model_reranker": "none"}, {"model_reranker": "route_union"},
                    {"query_aspect_recall": True}, {"aspect_coverage_selection": True},
                    {"child_search_context": True}, {"retrieval_candidates": 40}):
        with pytest.raises(ValueError):
            Settings(**(kwargs | changes))
    monkeypatch.setenv("AGENT_RERANKER_INPUT", mode)
    assert Settings(**{key: value for key, value in kwargs.items() if key != "reranker_input"}).reranker_input == mode


@pytest.mark.parametrize("mode", ["within_chain", "cross_chain"])
def test_service_forwards_chain_mode_but_returns_original_parent_source(monkeypatch, mode):
    from meeting_agent.hybrid_retrieval import RetrievalService

    _clean_environment(monkeypatch)
    hierarchy = _source()
    chosen = hierarchy.children[-1]
    candidates = [{"chunk_id": chosen.chunk_id, "rank": 1, "score": 0.5}]
    monkeypatch.setattr("meeting_agent.hybrid_retrieval.lexical_ranking", lambda *args: candidates)
    index_calls = []
    def search(workspace, meeting, chunks, query, **kwargs):
        index_calls.append((workspace, meeting, query, kwargs))
        return candidates
    index = SimpleNamespace(search=search)
    settings = Settings(_env_file=None, model_reranker="fused20", reranker_input=mode,
                        budget_parent_passages=True, chunking_engine="v31", retrieval_fallback=False)
    scorer = _scorer()
    service = RetrievalService(settings, index=index, reranker=scorer)
    evidence, trace = service.retrieve_hierarchy("workspace", "m", hierarchy, "Where?", [], mode="hybrid")
    expected, _ = build_model_contexts(hierarchy, allow_cross_parent=mode == "cross_chain")
    assert scorer.calls == [("Where?", [expected[chosen.chunk_id]["text"]])]
    assert trace["candidate_ids"] == [chosen.chunk_id]
    assert trace["model_reranking"]["input_granularity"] == mode
    assert evidence and all(item.text == hierarchy.transcript[item.char_start:item.char_end] for item in evidence)
    assert sum(len(item.text) for item in evidence) <= 6000
    assert all("Context (source chars" not in item.text for item in evidence)
    assert index_calls == [("workspace", "m", "Where?", {"limit": 20, "exact": True})]
