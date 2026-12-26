"""Question-only query expansion and source-preserving aspect selection."""

import pytest

from meeting_agent.aspect_recall import aspect_queries, coverage_select
from meeting_agent.chunking import ChunkHierarchy, _chunk
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig


def test_queries_use_question_only_and_keep_reference_context():
    question = "What colour was proposed, and why did they choose it?"
    queries = aspect_queries(question)
    assert len(queries) == 2 and "Question context: What colour was proposed" in queries[1]
    assert "yellow" not in " ".join(queries)
    assert aspect_queries("What hardware, cost, and schedule were discussed?") == []
    with pytest.raises(ValueError):
        aspect_queries("")


def make_source():
    text = "Alice: Communication uses infrared.\nBob: Processing is on the remote.\nCara: Other hardware.\n"
    parents = []
    children = []
    start = 0
    for i, line in enumerate(text.splitlines(keepends=True)):
        p = _chunk("m", text, start, start + len(line), i, [], "p")
        parents.append(p)
        children.append(
            p.model_copy(update={"chunk_id": "c" + p.chunk_id, "parent_id": p.chunk_id})
        )
        start += len(line)
    return ChunkHierarchy(
        children=children,
        parents=parents,
        transcript=text,
        config=RefinedSemanticChunkingConfig(),
        diagnostics={},
    )


def test_selection_reserves_distinct_aspect_parents_and_does_not_change_candidates():
    h = make_source()
    a, b, c = [x.chunk_id for x in h.children]
    rows = [{"chunk_id": c, "rank": 1}, {"chunk_id": a, "rank": 2}, {"chunk_id": b, "rank": 3}]
    maps = [{a: 3, b: 1, c: 2}, {a: 1, b: 3, c: 2}]
    returned, trace = coverage_select(
        h, rows, "communication and processing?", maps, top_k=2, max_chars=90
    )
    assert returned[0].char_start == 0 and returned[1].char_start == h.parents[1].char_start
    assert rows[0]["chunk_id"] == c
    assert sum(len(x.text) for x in returned) <= 90
    assert trace["aspect_selection"]["support_status"].startswith("relevance heuristic")


def test_empty_aspects_restore_exact_r1_packer():
    h = make_source()
    rows = [{"chunk_id": c.chunk_id, "rank": i + 1} for i, c in enumerate(h.children)]
    assert coverage_select(h, rows, "?", []) == pack_parent_context(h, rows, "?")


def test_source_scope_and_bad_scores_fail():
    h = make_source()
    with pytest.raises(ValueError):
        coverage_select(h, [{"chunk_id": "other"}], "?", [])
    rows = [{"chunk_id": h.children[0].chunk_id}]
    with pytest.raises(ValueError):
        coverage_select(h, rows, "?", [{"other": 1}])


def test_budget_unresolved_is_explicit_and_never_adds_space():
    h = make_source()
    ids = [c.chunk_id for c in h.children]
    rows = [{"chunk_id": i} for i in ids]
    result, trace = coverage_select(h, rows, "?", [{i: 1 for i in ids}], max_chars=5)
    assert trace["aspect_selection"]["decisions"][0]["status"] == "unresolved_gate_or_budget"
    assert sum(len(x.text) for x in result) <= 5


def test_aspect_flags_are_independent_and_require_frozen_r1(monkeypatch):
    import os

    from meeting_agent.config import Settings

    for key in os.environ:
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    args = dict(
        _env_file=None,
        model_reranker="fused20",
        chunking_engine="v31",
        budget_parent_passages=True,
        retrieval_fallback=False,
    )
    assert Settings(**args, query_aspect_recall=True).query_aspect_recall
    assert Settings(**args, aspect_coverage_selection=True).aspect_coverage_selection
    with pytest.raises(ValueError):
        Settings(**args, query_aspect_recall=True, aspect_coverage_selection=True)
    with pytest.raises(ValueError):
        Settings(_env_file=None, query_aspect_recall=True)
