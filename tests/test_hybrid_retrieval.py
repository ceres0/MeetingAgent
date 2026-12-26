import pytest
from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService, lexical_ranking, pack_context, rrf
from meeting_agent.provider import FakeModel
from meeting_agent.retrieval import chunk_transcript, retrieve_for_question
from meeting_agent.schemas import MeetingInput
from meeting_agent.vector_index import IndexNotReady


class StubIndex:
    def __init__(self, rows=None, failure=None):
        self.rows = rows or []
        self.failure = failure
        self.calls = []

    def search(self, workspace, meeting, chunks, query, limit, exact):
        self.calls.append((workspace, meeting, query, limit, exact))
        if self.failure:
            raise self.failure
        return self.rows[:limit]


def settings(tmp_path, mode="hybrid", fallback=True):
    return Settings(_env_file=None, data_dir=tmp_path, provider="fake", retrieval_mode=mode,
                    retrieval_structure="legacy",
                    retrieval_fallback=fallback)


def test_single_original_query_works_for_all_controlled_modes(tmp_path):
    chunks = chunk_transcript("m", "甲：最终决定内部灰度。\n乙：确认引用规则。", max_chars=16)
    index = StubIndex([{"chunk_id": c.chunk_id, "score": 0.9, "rank": i} for i, c in enumerate(chunks, 1)])
    service = RetrievalService(settings(tmp_path), index=index)
    for mode in ["bm25", "dense", "hybrid"]:
        evidence, diag = service.controlled("a", "m", chunks, "最终发布安排", [], mode=mode)
        assert evidence
        assert diag["actual_mode"] == mode and not diag["fallback"]
        assert diag["packer_version"] == "shared-whole-context-v1"
        assert diag["rrf_constant"] == 60
    assert all(call[0] == "a" and call[1] == "m" and call[4] is True for call in index.calls)


def test_existing_bm25_mode_does_not_access_vector_services(tmp_path):
    chunks = chunk_transcript("m", "王芳：由我准备验收。")
    service = RetrievalService(settings(tmp_path, mode="bm25"), index=StubIndex(failure=AssertionError("must not call")))
    actual, diag = service.retrieve("a", "m", chunks, "谁准备验收", [])
    expected, _ = retrieve_for_question(chunks, "谁准备验收", [])
    assert actual == expected
    assert diag["actual_mode"] == "bm25"
    assert not diag["fallback"]


def test_fallback_is_explicit_and_controlled_evaluation_never_falls_back(tmp_path):
    chunks = chunk_transcript("m", "王芳：由我准备验收。")
    service = RetrievalService(settings(tmp_path), index=StubIndex(failure=IndexNotReady("sensitive hidden text")))
    evidence, diag = service.retrieve("a", "m", chunks, "准备验收", [])
    assert evidence and diag["requested_mode"] == "hybrid" and diag["actual_mode"] == "bm25"
    assert diag["fallback"] and diag["fallback_reason"] == "IndexNotReady"
    assert "sensitive" not in str(diag)
    with pytest.raises(IndexNotReady):
        service.controlled("a", "m", chunks, "准备验收", [], mode="hybrid")
    strict = RetrievalService(settings(tmp_path, fallback=False), index=service._index)
    with pytest.raises(IndexNotReady):
        strict.retrieve("a", "m", chunks, "准备验收", [])


def test_rrf_uses_ranks_not_incommensurable_raw_scores():
    first = [{"chunk_id": "a", "score": 1000}, {"chunk_id": "b", "score": 0}]
    second = [{"chunk_id": "b", "score": 0.8}, {"chunk_id": "c", "score": 0.7}]
    merged = rrf([first, second])
    assert merged[0]["chunk_id"] == "b"
    assert merged[0]["score"] == pytest.approx(1 / 62 + 1 / 61)
    assert rrf([[first[0], first[0]]])[0]["score"] == pytest.approx(1 / 61)


def test_shared_packer_preserves_noncontiguous_source_positions():
    transcript = "A: 第一项决定。\r\nB: 普通背景。\r\nC: 后续修改。\r\n"
    chunks = chunk_transcript("m", transcript, max_chars=15)
    ranked = [{"chunk_id": chunks[0].chunk_id}, {"chunk_id": chunks[-1].chunk_id}]
    evidence, diag = pack_context(chunks, ranked, "决定", max_chars=30, temporal=False)
    assert sum(len(c.text) for c in evidence) <= 30
    assert all(transcript[c.char_start:c.char_end] == c.text for c in evidence)
    assert len(evidence) == 2
    assert diag["source_ordinals"] == [chunks[0].ordinal, chunks[-1].ordinal]


def test_foreign_or_unknown_candidate_cannot_enter_context(tmp_path):
    chunks = chunk_transcript("m", "A: A valid source.")
    with pytest.raises(ValueError):
        pack_context(chunks, [{"chunk_id": "other"}], "source")
    service = RetrievalService(settings(tmp_path), index=StubIndex())
    with pytest.raises(ValueError):
        service.controlled("a", "other", chunks, "source", [], mode="dense")


def test_lexical_ranker_has_no_embedding_dependency():
    chunks = chunk_transcript("m", "角色：查询验收安排。")
    assert lexical_ranking(chunks, "验收")
    assert lexical_ranking(chunks, "plutoniumxyz") == []


def test_api_index_requires_scope_and_returns_safe_backend_failure(tmp_path, monkeypatch):
    from meeting_agent.hybrid_retrieval import RetrievalService

    tokens = {"a": "token-a-1234567890", "b": "token-b-1234567890"}
    calls = []

    def fail(self, scope, meeting_id, chunks, *, force=False):
        calls.append((scope, meeting_id))
        raise IndexNotReady("sensitive backend details")

    monkeypatch.setattr(RetrievalService, "index_meeting", fail)
    config = settings(tmp_path).model_copy(update={"api_tokens": Settings(_env_file=None, api_tokens=tokens).api_tokens})
    with TestClient(create_app(config, FakeModel())) as client:
        headers = {"X-API-Key": tokens["a"]}
        meeting = client.post("/v1/meetings", headers=headers,
            json=MeetingInput(title="index", transcript="原文保持不变。").model_dump(mode="json")).json()
        path = f"/v1/meetings/{meeting['meeting_id']}/index"
        assert client.post(path, headers={"X-API-Key": tokens["b"]}).status_code == 404
        assert calls == []
        response = client.post(path, headers=headers)
        assert response.status_code == 503 and "sensitive" not in response.text
        assert calls == [("a", meeting["meeting_id"])]
