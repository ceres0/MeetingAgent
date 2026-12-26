"""Source-only experimental policies preserve membership and explicit question intent."""

from types import SimpleNamespace

import pytest

from meeting_agent.retrieval_experiments import balanced_facet_order, diverse_order, question_facets


def test_question_facets_preserve_full_question_and_never_invent_missing_entities():
    q = "How does it communicate, and where is the processing done?"
    facets = question_facets(q)
    assert len(facets) == 2
    assert all(f.startswith(q + "\n") for f in facets)
    assert "Focus on this part: where is the processing done" in facets[1]


def test_single_noun_list_is_not_artificially_split():
    q = "Which hardware, shipping, and labor costs were reported?"
    assert question_facets(q) == [q]


def test_many_facets_are_grouped_without_discarding_question_text():
    q = "Who? When? Where? Why? How?"
    f = question_facets(q)
    assert len(f) == 3 and all(x.startswith(q) for x in f)
    assert "Where; Why; How" in f[-1]


def test_facet_round_robin_keeps_exact_candidate_set_and_auditable_selection():
    candidates = [{"chunk_id": x, "rank": i + 1, "score": 0.5} for i, x in enumerate("abc")]
    first = {"a": 3, "b": 2, "c": 1}
    second = {"a": 2, "b": 1, "c": 3}
    result = balanced_facet_order(candidates, [first, second])
    assert [r["chunk_id"] for r in result] == ["a", "c", "b"]
    assert result[1]["selected_by_facet"] == 1
    assert candidates[0]["rank"] == 1 and candidates[0]["score"] == 0.5
    with pytest.raises(ValueError):
        balanced_facet_order(candidates, [])
    with pytest.raises(ValueError):
        balanced_facet_order(candidates, [{"a": 1}])


def fixtures():
    candidates = [{"chunk_id": x, "rank": i + 1} for i, x in enumerate("abc")]
    scores = {"a": 1, "b": 0.9, "c": 0.8}
    children = {x: SimpleNamespace(text="Original statement.") for x in "abc"}
    vectors = {"a": [1, 0], "b": [1, 0], "c": [0, 1]}
    return candidates, scores, children, vectors


def test_diversity_changes_order_not_membership_or_source():
    c, s, children, v = fixtures()
    out = diverse_order(c, s, children, v)
    assert [r["chunk_id"] for r in out] == ["a", "c", "b"]
    assert children["b"].text == "Original statement."
    assert [r["chunk_id"] for r in diverse_order(c, s, children, v, relevance_weight=1)] == [
        "a",
        "b",
        "c",
    ]


def test_corrections_withdrawals_and_confirmations_are_not_merged_into_old_statement():
    c, s, children, v = fixtures()
    children["b"].text = "Correction: the previous proposal is withdrawn."
    result = diverse_order(c, s, children, v)
    assert result[1]["chunk_id"] == "b" and result[1]["redundancy"] == 0
    assert result[1]["relation_role"] in ("withdrawal", "correction")


@pytest.mark.parametrize("bad", [-1, 1.1])
def test_bad_diversity_weight(bad):
    with pytest.raises(ValueError):
        diverse_order(*fixtures(), relevance_weight=bad)


def test_missing_nonfinite_and_mismatched_vectors_rejected():
    c, s, ch, v = fixtures()
    with pytest.raises(ValueError):
        diverse_order(c, s, ch, {"a": [1, 0]})
    with pytest.raises(ValueError):
        diverse_order(c, s, ch, v | {"b": [float("nan"), 0]})
    with pytest.raises(ValueError):
        diverse_order(c, s, ch, v | {"b": [1, 0, 0]})


def test_rerank_input_modes_preserve_index_source_and_bind_context_provenance():
    from meeting_agent.chunking import ChunkHierarchy, _chunk, _structure
    from meeting_agent.model_reranking import rerank_source_pool
    from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig

    text = "Alice: Should we ship on Friday?\nBob: Yes.\n"
    segments = _structure(text, [])[1]
    edge = text.index("Bob:")
    parent = _chunk("m", text, 0, len(text), 0, segments, "p")
    children = [
        _chunk("m", text, a, b, i, segments, "c").model_copy(update={"parent_id": parent.chunk_id})
        for i, (a, b) in enumerate([(0, edge), (edge, len(text))])
    ]
    h = ChunkHierarchy(
        children=children,
        parents=[parent],
        transcript=text,
        config=RefinedSemanticChunkingConfig(),
        diagnostics={},
    )
    original = [c.model_dump() for c in children]
    seen = []
    scorer = SimpleNamespace(
        fingerprint="test-only",
        score=lambda q, ts: seen.append(ts) or [{"score": 1, "pair_tokens": 12} for t in ts],
    )
    candidate = [{"chunk_id": children[1].chunk_id, "rank": 1}]
    _, plain = rerank_source_pool(h, candidate, "When?", scorer)
    _, context = rerank_source_pool(h, candidate, "When?", scorer, input_mode="context")
    _, whole = rerank_source_pool(h, candidate, "When?", scorer, input_mode="parent")
    assert seen[0] == [children[1].text]
    assert "Should we ship on Friday?" in seen[1][0]
    assert seen[2] == [text]
    assert len(context["input_source_spans"][0]) > 1
    assert whole["input_source_spans"][0] == [(0, len(text))]
    assert plain["input_granularity"] == "original_child_text"
    assert [c.model_dump() for c in children] == original


def test_input_modes_cannot_silently_combine_with_route_union(monkeypatch):
    import os

    from meeting_agent.config import Settings

    for key in os.environ:
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    with pytest.raises(ValueError):
        Settings(_env_file=None, reranker_input="parent")
    with pytest.raises(ValueError):
        Settings(_env_file=None, reranker_input="parent", model_reranker="route_union")
    s = Settings(
        _env_file=None,
        reranker_input="context",
        model_reranker="fused20",
        budget_parent_passages=True,
        chunking_engine="v31",
        retrieval_fallback=False,
    )
    assert s.reranker_input == "context"


def test_standard_route_depth_and_final_limit_are_independent(monkeypatch):
    import os

    from meeting_agent.chunking import ChunkHierarchy, _chunk
    from meeting_agent.config import Settings
    from meeting_agent.hybrid_retrieval import RetrievalService
    from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
    from meeting_agent.schemas import RetrievalFilters

    for key in os.environ:
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    text = "".join(f"Alice: detail {i} budget.\n" for i in range(50))
    parent = _chunk("m", text, 0, len(text), 0, [], "p")
    children = []
    cursor = 0
    for line in text.splitlines(keepends=True):
        children.append(
            _chunk("m", text, cursor, cursor + len(line), len(children), [], "c").model_copy(
                update={"parent_id": parent.chunk_id}
            )
        )
        cursor += len(line)
    h = ChunkHierarchy(
        children=children,
        parents=[parent],
        transcript=text,
        config=RefinedSemanticChunkingConfig(),
        diagnostics={},
    )
    limits = []
    monkeypatch.setattr(
        "meeting_agent.hybrid_retrieval.lexical_ranking",
        lambda ch, query, limit: [
            {"chunk_id": x.chunk_id, "rank": i + 1, "score": None} for i, x in enumerate(ch[:limit])
        ],
    )

    class Index:
        def search(self, w, m, ch, q, **kw):
            limits.append(kw["limit"])
            return [
                {"chunk_id": x.chunk_id, "rank": i + 1, "score": 0.5}
                for i, x in enumerate(ch[::-1][: kw["limit"]])
            ]

    for route, final in ((20, 40), (40, 20)):
        s = Settings(_env_file=None, standard_route_candidates=route, retrieval_candidates=final)
        _, trace = RetrievalService(s, index=Index()).retrieve_hierarchy(
            "w", "m", h, "budget", [], mode="hybrid", filters=RetrievalFilters()
        )
        assert limits[-1] == route and len(trace["candidate_ids"]) == final
        assert trace["route_candidate_limit"] == route
    assert Settings(_env_file=None).standard_route_candidates is None
