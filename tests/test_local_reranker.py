"""Ranking contracts and cache mechanics; synthetic backend is not a quality eval."""

import math
import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from meeting_agent.local_reranker import LocalCrossEncoder, rank_by_scores


def candidates():
    return [
        {"chunk_id": "a", "rank": 1, "score": 0.03},
        {"chunk_id": "b", "rank": 2, "score": 0.02},
    ]


def test_rank_changes_only_order_with_traceable_original_scores():
    source = candidates()
    result = rank_by_scores(source, {"a": -5.0, "b": 2.0})
    assert [r["chunk_id"] for r in result] == ["b", "a"]
    assert result[0]["initial_rank"] == 2 and result[0]["initial_score"] == 0.02
    assert source == candidates()


def test_ties_keep_original_order_and_limit():
    assert rank_by_scores(candidates(), {"a": 1, "b": 1}, limit=1)[0]["chunk_id"] == "a"
    assert rank_by_scores([], {}, limit=20) == []


@pytest.mark.parametrize(
    "scores",
    [
        {"a": 1},
        {"a": 1, "b": 1, "extra": 0},
        {"a": math.nan, "b": 1},
        {"a": math.inf, "b": 1},
        {"a": True, "b": 1},
        {"a": "bad", "b": 1},
    ],
)
def test_invalid_scores_rejected(scores):
    with pytest.raises(ValueError):
        rank_by_scores(candidates(), scores)


def test_duplicate_ids_and_bad_limits_rejected():
    with pytest.raises(ValueError):
        rank_by_scores(candidates() * 2, {"a": 1, "b": 2})
    with pytest.raises(ValueError):
        rank_by_scores(candidates(), {"a": 1, "b": 2}, limit=0)


class Values:
    def __init__(self, values):
        self.values = values

    def sum(self, dim):
        return self

    def tolist(self):
        return self.values

    def reshape(self, *args):
        return self

    def float(self):
        return self


def synthetic_cache_scorer():
    scorer = object.__new__(LocalCrossEncoder)
    scorer.batch_size = 2
    scorer.maximum_tokens = 100
    scorer.fingerprint = "synthetic-test-only"
    scorer.torch = SimpleNamespace(inference_mode=nullcontext)
    scorer.db = sqlite3.connect(":memory:")
    scorer.db.execute(
        "CREATE TABLE scores(fingerprint TEXT,query_hash TEXT,text_hash TEXT,score REAL,tokens INTEGER,PRIMARY KEY(fingerprint,query_hash,text_hash))"
    )
    scorer.stats = {"cache_hits": 0, "inferred_pairs": 0, "forward_calls": 0, "network_calls": 0}

    def tokenize(pairs, **kwargs):
        assert kwargs["truncation"] is False
        return {"attention_mask": Values([len(q) + len(t) + 4 for q, t in pairs])}

    scorer.tokenizer = tokenize
    scorer.model = lambda **kw: SimpleNamespace(
        logits=Values([float(n) for n in kw["attention_mask"].values])
    )
    return scorer


def test_cache_deduplicates_inputs_and_never_contains_plaintext():
    s = synthetic_cache_scorer()
    first = s.score("query", ["text", "text", "different"])
    assert first[0]["score"] == first[1]["score"]
    assert first[1]["reused_duplicate"]
    assert s.stats["inferred_pairs"] == 2
    again = s.score("query", ["text", "different"])
    assert all(r["cached"] for r in again)
    assert s.stats["inferred_pairs"] == 2
    assert not any(
        "query" in str(row) or "different" in str(row)
        for row in s.db.execute("SELECT * FROM scores")
    )
    s.close()


def test_overlength_fails_before_inference_or_cache_write():
    s = synthetic_cache_scorer()
    with pytest.raises(ValueError, match="refusing silent truncation"):
        s.score("query", ["x" * 100])
    assert s.stats["forward_calls"] == 0
    assert s.db.execute("SELECT count(*) FROM scores").fetchone()[0] == 0
    s.close()


def test_nonfinite_output_and_nonempty_input_contract():
    s = synthetic_cache_scorer()
    s.model = lambda **kw: SimpleNamespace(logits=Values([float("nan")]))
    with pytest.raises(ValueError, match="invalid cross-encoder"):
        s.score("q", ["doc"])
    with pytest.raises(ValueError):
        s.score("", ["doc"])
    with pytest.raises(ValueError):
        s.score("q", ["  "])
    s.close()


def test_source_pool_checks_scope_before_scoring():
    from meeting_agent.chunking import ChunkHierarchy, _chunk
    from meeting_agent.model_reranking import rerank_source_pool
    from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig

    text = "Alice: Ship tomorrow.\n"
    p = _chunk("m", text, 0, len(text), 0, [], "p")
    c = p.model_copy(update={"chunk_id": "c", "parent_id": p.chunk_id})
    h = ChunkHierarchy(
        children=[c],
        parents=[p],
        transcript=text,
        config=RefinedSemanticChunkingConfig(),
        diagnostics={},
    )
    calls = []
    scorer = SimpleNamespace(
        fingerprint="synthetic",
        score=lambda q, ts: calls.append(ts) or [{"score": 1, "pair_tokens": 8}],
    )
    rows, trace = rerank_source_pool(h, [{"chunk_id": "c", "rank": 1}], "When?", scorer)
    assert calls == [[text]] and rows[0]["chunk_id"] == "c"
    assert trace["input_granularity"] == "original_child_text"
    with pytest.raises(ValueError):
        rerank_source_pool(h, [{"chunk_id": "missing"}], "When?", scorer)
    assert len(calls) == 1


def test_runtime_model_flag_is_opt_in_and_rejects_mixed_experiments(monkeypatch):
    import os

    from meeting_agent.config import Settings

    for key in os.environ:
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    assert Settings(_env_file=None).model_reranker == "none"
    with pytest.raises(ValueError):
        Settings(_env_file=None, model_reranker="fused20")
    allowed = dict(
        _env_file=None,
        model_reranker="route_union",
        budget_parent_passages=True,
        chunking_engine="v31",
        retrieval_fallback=False,
    )
    assert Settings(**allowed).model_reranker == "route_union"
    for extra in (
        {"context_packing": "budget_crop"},
        {"dependency_protect_cut": True},
        {"retrieval_candidates": 40},
        {"child_search_context": True},
    ):
        with pytest.raises(ValueError):
            Settings(**(allowed | extra))


def test_downloader_refuses_to_replace_frozen_model_before_network(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts/download_local_reranker.py"
    spec = importlib.util.spec_from_file_location("download_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest = tmp_path / "reports/reranker-v1/model-manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("frozen")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileExistsError, match="Frozen model"):
        module.main()
    assert manifest.read_text() == "frozen"
