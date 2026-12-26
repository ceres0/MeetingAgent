"""Opt-in retrieval pipeline contracts using synthetic source data and local fakes."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import meeting_agent.hybrid_retrieval as retrieval_module
from meeting_agent.api import create_app
from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import (
    MeetingInput,
    Plan,
    RetrievalFilters,
    RunRequest,
    TranscriptSegment,
)
from meeting_agent.storage import Store
from meeting_agent.vector_index import IndexNotReady, VectorIndexError
from meeting_agent.workflow import Workflow


class RecordingIndex:
    def __init__(self, *, failure=None, rotate=False, violate_filter=False):
        self.failure = failure
        self.rotate = rotate
        self.violate_filter = violate_filter
        self.calls = []

    def search(self, workspace, meeting, children, question, *, limit, exact, filters=None):
        self.calls.append({"workspace": workspace, "meeting": meeting, "children": list(children),
                           "question": question, "limit": limit, "exact": exact, "filters": filters})
        if self.failure is not None:
            raise self.failure
        eligible = children if self.violate_filter else filter_chunks(children, filters)
        offset = (len(self.calls) - 1) * 35 if self.rotate else 0
        ranked = eligible[offset:] + eligible[:offset]
        return [{"chunk_id": child.chunk_id, "rank": rank, "score": 1 / rank}
                for rank, child in enumerate(ranked[:limit], 1)]


def settings(tmp_path, **options):
    return Settings(_env_file=None, data_dir=tmp_path, **{
        "provider": "fake", "retrieval_mode": "hybrid", "retrieval_pipeline": "aspect",
        "retrieval_structure": "parent_child", "child_chunking": "turn",
        "parent_chunking": "topic", "chunking_backend": "lexical",
        "context_packing": "coverage", "retrieval_candidates": 20,
        "retrieval_route_candidates": 50, "retrieval_pool_candidates": 80,
        **options,
    })


def source():
    # Source constraints are deliberately absent from the words being searched.
    texts = ["Release owner is assigned.\n", "Release schedule confirmed.\n",
             "Release finance is pending.\n", "Release owner changed later.\n"]
    metadata = [("Alice", "launch", 0), ("Bob", "launch", 10),
                ("Alice", "finance", 20), ("Alice", "launch", 100)]
    offset, segments = 0, []
    for text, (speaker, topic, timestamp) in zip(texts, metadata, strict=True):
        segments.append(TranscriptSegment(char_start=offset, char_end=offset + len(text),
            speaker=speaker, topic=topic, timestamp_start=timestamp, timestamp_end=timestamp + 5))
        offset += len(text)
    return build_hierarchy("meeting", "".join(texts), segments=segments,
        config=ChunkingConfig(child_strategy="turn", parent_strategy="topic"))


def exact_filter():
    return RetrievalFilters(speaker="Alice", topic="launch", timestamp_start=0, timestamp_end=5)


def assert_source_evidence(hierarchy, evidence, max_chars=6000, top_k=6):
    assert len(evidence) <= top_k
    assert sum(len(chunk.text) for chunk in evidence) <= max_chars
    for chunk in evidence:
        assert chunk.meeting_id == "meeting"
        assert chunk.text == hierarchy.transcript[chunk.char_start:chunk.char_end]


def test_aspect_routes_have_independent_recall_pool_and_return_depths(tmp_path):
    hierarchy = build_hierarchy("meeting", "Topic: release\n" + "".join(
        f"Speaker{index}: Release schedule owner update {index}.\n" for index in range(105))
        + "Topic: history\n" + "".join(
            f"Historian{index}: Historical background review {index}.\n" for index in range(105)),
        config=ChunkingConfig(child_strategy="turn", parent_strategy="topic"))
    index = RecordingIndex(rotate=True)
    service = RetrievalService(settings(tmp_path, retrieval_reranking="rrf"), index=index)
    question = "Release schedule and owner?"
    evidence, diagnostics = service.retrieve_aspects("workspace", "meeting", hierarchy, question,
        [question, "Release schedule", "Release owner"], mode="hybrid",
        aspects=["Release schedule", "Release owner"])
    assert [call["question"] for call in index.calls] == [question, "Release schedule", "Release owner"]
    assert all(call["limit"] == 50 and call["exact"] for call in index.calls)
    assert all(call["workspace"] == "workspace" and call["meeting"] == "meeting" for call in index.calls)
    assert all(call["children"] == hierarchy.children for call in index.calls)
    assert diagnostics["route_candidate_limit"] == 50
    assert diagnostics["pool_candidate_limit"] == 80
    assert len(diagnostics["pool_candidate_ids"]) == 80
    assert diagnostics["candidate_limit"] == len(diagnostics["candidate_ids"]) == 20
    assert diagnostics["raw_unique_candidate_count"] > 80
    assert [route["source"] for route in diagnostics["query_routes"]] == ["original", "aspect", "aspect"]
    assert [route["rrf_weight"] for route in diagnostics["query_routes"]] == [1.0, 0.5, 0.5]
    assert all(route["bm25_count"] == route["dense_count"] == 50
               for route in diagnostics["query_routes"])
    for row in diagnostics["candidate_ranks"]:
        for provenance in row["query_provenance"]:
            assert provenance["rrf_weight"] == (0.5 if provenance["source"] == "original" else 0.25)
    assert_source_evidence(hierarchy, evidence)


def test_filters_apply_to_each_route_without_changing_dense_source_manifest(tmp_path, monkeypatch):
    hierarchy, index = source(), RecordingIndex()
    service = RetrievalService(settings(tmp_path), index=index)
    lexical_calls, lexical = [], retrieval_module.lexical_ranking

    def record_lexical(children, query, limit):
        lexical_calls.append((list(children), query, limit))
        return lexical(children, query, limit)

    monkeypatch.setattr(retrieval_module, "lexical_ranking", record_lexical)
    evidence, diagnostics = service.retrieve_aspects("workspace", "meeting", hierarchy,
        "Release owner schedule", ["Release owner", "Release schedule"], mode="hybrid",
        aspects=["Release owner", "Release schedule"], filters=exact_filter())
    eligible = filter_chunks(hierarchy.children, exact_filter())
    assert len(eligible) == 1
    assert len(lexical_calls) == len(index.calls) == 3
    assert all(children == eligible and limit == 50 for children, _, limit in lexical_calls)
    assert all(call["children"] == hierarchy.children and call["filters"] == exact_filter()
               for call in index.calls)
    assert diagnostics["candidate_ids"] == [eligible[0].chunk_id]
    assert diagnostics["eligible_child_count"] == 1
    assert diagnostics["filters"] == exact_filter().model_dump(exclude_none=True)
    context = "".join(chunk.text for chunk in evidence)
    assert "Release owner is assigned" in context
    assert "Release schedule confirmed" in context  # Same-topic reply supplies discussion context.
    assert "finance" not in context and "changed later" not in context
    assert_source_evidence(hierarchy, evidence)


@pytest.mark.parametrize("failure", [IndexNotReady("SECRET_BACKEND_DETAIL"), None])
def test_vector_failure_or_filter_violation_falls_back_without_relaxing_filters(tmp_path, failure):
    hierarchy = source()
    index = RecordingIndex(failure=failure, violate_filter=failure is None)
    service = RetrievalService(settings(tmp_path), index=index)
    evidence, diagnostics = service.retrieve("workspace", "meeting", hierarchy.children,
        "Release owner schedule", ["Release owner", "Release schedule"],
        aspects=["Release owner", "Release schedule"], filters=exact_filter())
    expected = filter_chunks(service.prepare_hierarchy("workspace", "meeting", hierarchy.children).children,
                             exact_filter())
    assert diagnostics["fallback"] is True
    assert diagnostics["actual_mode"] == "bm25" and diagnostics["requested_mode"] == "hybrid"
    assert diagnostics["candidate_ids"] == [expected[0].chunk_id]
    assert diagnostics["filters"] == exact_filter().model_dump(exclude_none=True)
    assert diagnostics["fallback_reason"] == ("IndexNotReady" if failure is not None else "VectorIndexError")
    assert "SECRET_BACKEND_DETAIL" not in str(diagnostics)
    assert len(index.calls) == 1
    assert "finance" not in "".join(chunk.text for chunk in evidence)
    assert "changed later" not in "".join(chunk.text for chunk in evidence)
    assert_source_evidence(hierarchy, evidence)


def test_direct_aspect_retrieval_never_silently_falls_back(tmp_path):
    index = RecordingIndex(failure=IndexNotReady("unavailable"))
    service = RetrievalService(settings(tmp_path), index=index)
    with pytest.raises(IndexNotReady):
        service.retrieve_aspects("workspace", "meeting", source(), "release", [], mode="hybrid")


def test_disabling_fallback_keeps_filter_violation_visible(tmp_path):
    index = RecordingIndex(violate_filter=True)
    service = RetrievalService(settings(tmp_path, retrieval_fallback=False), index=index)
    with pytest.raises(VectorIndexError, match="structured filters"):
        service.retrieve("workspace", "meeting", source().children, "Release owner", [],
                         filters=exact_filter())


def test_bm25_aspect_route_and_empty_filter_result_never_access_vector_index(tmp_path):
    hierarchy, index = source(), RecordingIndex(failure=AssertionError("must not search"))
    service = RetrievalService(settings(tmp_path), index=index)
    evidence, diagnostics = service.retrieve_aspects("workspace", "meeting", hierarchy,
        "Release owner? Release schedule?", [], mode="bm25", filters=exact_filter())
    assert evidence and diagnostics["actual_mode"] == "bm25"
    assert diagnostics["planning"]["actual_backend"] == "deterministic"
    assert diagnostics["aspect_count"] == 2
    empty, diagnostics = service.retrieve_aspects("workspace", "meeting", hierarchy,
        "Release owner", [], mode="hybrid", filters=RetrievalFilters(speaker="Missing speaker"))
    assert empty == [] and diagnostics["eligible_child_count"] == 0
    assert index.calls == []


def test_metadata_only_fallback_requires_a_nonempty_exact_filter(tmp_path):
    service = RetrievalService(settings(tmp_path), index=RecordingIndex())
    for constraint, expected in [(exact_filter(), True), (None, False), (RetrievalFilters(), False)]:
        evidence, diagnostics = service.retrieve_aspects("workspace", "meeting", source(),
            "plutoniumxyz", ["plutoniumxyz"], mode="bm25", filters=constraint)
        assert diagnostics["metadata_only_fallback"] is expected
        assert bool(evidence) is expected


@pytest.mark.parametrize("workspace,meeting,mode", [
    ("", "meeting", "hybrid"), ("workspace", "other-meeting", "hybrid"),
    ("workspace", "meeting", "unsupported"),
])
def test_invalid_scope_and_mode_fail_before_any_index_access(tmp_path, workspace, meeting, mode):
    index = RecordingIndex()
    service = RetrievalService(settings(tmp_path), index=index)
    with pytest.raises(ValueError):
        service.retrieve_aspects(workspace, meeting, source(), "Release", [], mode=mode)
    assert index.calls == []


@pytest.mark.parametrize("policy,temporal,expected_temporal", [
    ("coverage", True, True), ("coverage", False, False), ("coalesced", True, False),
])
def test_service_honors_packing_policy_and_temporal_flag(tmp_path, policy, temporal, expected_temporal):
    service = RetrievalService(settings(tmp_path, context_packing=policy, context_temporal=temporal),
                               index=RecordingIndex())
    hierarchy = source()
    evidence, diagnostics = service.retrieve_aspects("workspace", "meeting", hierarchy,
        "What is the final release owner?", ["Release owner"], mode="bm25", aspects=["Release owner"])
    assert diagnostics["packing_policy"] == policy
    assert diagnostics["temporal_intent"] is expected_temporal
    assert_source_evidence(hierarchy, evidence)


@pytest.mark.parametrize("enabled", [False, True])
def test_planned_aspects_affect_packing_only_under_separate_opt_in(tmp_path, monkeypatch, enabled):
    calls, packer = [], retrieval_module.pack_evidence_context
    rerank_calls, reranker = [], retrieval_module.rerank_candidates

    def record_packer(*args, **kwargs):
        calls.append(kwargs["aspects"])
        return packer(*args, **kwargs)

    def record_reranker(hierarchy, question, aspects, *args, **kwargs):
        rerank_calls.append(aspects)
        return reranker(hierarchy, question, aspects, *args, **kwargs)

    monkeypatch.setattr(retrieval_module, "pack_evidence_context", record_packer)
    monkeypatch.setattr(retrieval_module, "rerank_candidates", record_reranker)
    service = RetrievalService(settings(tmp_path, context_use_planned_aspects=enabled),
                               index=RecordingIndex())
    aspects = ["Release owner", "Release schedule"]
    evidence, _ = service.retrieve_aspects("workspace", "meeting", source(),
        "Release owner schedule", aspects, aspects=aspects, mode="bm25")
    assert evidence
    assert calls == [aspects if enabled else None]
    assert rerank_calls == [aspects]  # Reranking still receives question aspects in both arms.


def test_invalid_aspect_candidate_depths_fail_at_configuration_time(tmp_path):
    with pytest.raises(ValidationError, match="pool must contain"):
        settings(tmp_path, retrieval_candidates=100, retrieval_pool_candidates=80)
    standard = settings(tmp_path, retrieval_pipeline="standard",
                        retrieval_candidates=100, retrieval_pool_candidates=80)
    assert standard.retrieval_candidates == 100  # Standard retrieval does not use the new pool.


def test_default_flags_preserve_original_parent_packing(tmp_path, monkeypatch):
    for name in ("AGENT_RETRIEVAL_PIPELINE", "AGENT_CONTEXT_PACKING", "AGENT_RETRIEVAL_CANDIDATES",
                 "AGENT_RETRIEVAL_ROUTE_CANDIDATES", "AGENT_RETRIEVAL_POOL_CANDIDATES",
                 "AGENT_CONTEXT_USE_PLANNED_ASPECTS"):
        monkeypatch.delenv(name, raising=False)
    config = Settings(_env_file=None, data_dir=tmp_path, retrieval_mode="bm25",
                      retrieval_structure="parent_child", chunking_backend="lexical")
    assert config.retrieval_pipeline == "standard" and config.context_packing == "parent"
    assert config.context_use_planned_aspects is False
    assert (config.retrieval_route_candidates, config.retrieval_pool_candidates, config.retrieval_candidates) == (50, 80, 20)

    def forbidden(*args, **kwargs):
        raise AssertionError("opt-in retrieval must not run under default flags")

    monkeypatch.setattr(retrieval_module, "plan_retrieval", forbidden)
    monkeypatch.setattr(retrieval_module, "rerank_candidates", forbidden)
    monkeypatch.setattr(retrieval_module, "pack_evidence_context", forbidden)
    service = RetrievalService(config, index=RecordingIndex(failure=AssertionError("must not search")))
    hierarchy = source()
    evidence, diagnostics = service.retrieve("workspace", "meeting", hierarchy.children, "Release owner", [])
    prepared = service.prepare_hierarchy("workspace", "meeting", hierarchy.children)
    expected, _ = pack_parent_context(prepared, diagnostics["candidate_ranks"], "Release owner")
    assert evidence == expected
    assert diagnostics["strategy_version"] == "parent-child-rrf-v1"


class PlannedModel(FakeModel):
    def complete(self, stage, payload):
        if stage == "plan":
            return Plan(queries=["预算", "日期"], aspects=["预算金额", "最终日期"],
                        rationale="Synthetic question aspects.").model_dump(), {"provider": "fake"}
        return super().complete(stage, payload)


class RecordingRetriever:
    def __init__(self, *, pipeline, packing):
        self.settings = SimpleNamespace(retrieval_pipeline=pipeline, context_packing=packing)
        self.calls = []

    def retrieve(self, workspace, meeting, chunks, question, queries, *, max_chars, **options):
        self.calls.append({"workspace": workspace, "meeting": meeting, "queries": queries,
                           "max_chars": max_chars, **options})
        return chunks, {"synthetic": True}


@pytest.mark.parametrize("pipeline,packing,expects_aspects", [
    ("aspect", "parent", True), ("standard", "coverage", True),
    ("standard", "coalesced", False), ("standard", "parent", False),
])
def test_workflow_forwards_validated_plan_aspects_only_when_enabled(tmp_path, pipeline, packing, expects_aspects):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("workspace", MeetingInput(title="Fixture", transcript="甲：预算为 100。\n乙：日期周五。\n"))
    retriever = RecordingRetriever(pipeline=pipeline, packing=packing)
    workflow = Workflow(store, PlannedModel(), tmp_path / "checkpoints.sqlite", retriever=retriever)
    try:
        result = workflow.start("workspace", RunRequest(meeting_id=meeting["meeting_id"], question="预算与日期？"))
        assert result["status"] == "completed"
        assert len(retriever.calls) == 1
        call = retriever.calls[0]
        assert call["workspace"] == "workspace" and call["meeting"] == meeting["meeting_id"]
        assert call["queries"] == ["预算", "日期"] and call["max_chars"] == 6000
        assert ("aspects" in call) is expects_aspects
        if expects_aspects:
            assert call["aspects"] == ["预算金额", "最终日期"]
    finally:
        workflow.close()


def test_workflow_remains_compatible_with_legacy_retriever_without_new_keyword(tmp_path):
    class LegacyRetriever:
        def retrieve(self, workspace, meeting, chunks, question, queries, *, max_chars):
            return chunks, {"legacy": True}

    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("workspace", MeetingInput(title="Fixture", transcript="甲：预算为 100。\n"))
    workflow = Workflow(store, PlannedModel(), tmp_path / "checkpoints.sqlite", retriever=LegacyRetriever())
    try:
        result = workflow.start("workspace", RunRequest(meeting_id=meeting["meeting_id"], question="预算？"))
        assert result["status"] == "completed"
        assert result["result"]["retrieval_diagnostics"] == {"legacy": True}
    finally:
        workflow.close()


def test_aspect_api_rejects_foreign_workspace_before_retrieval(tmp_path, monkeypatch):
    tokens = {"alpha": "alpha-token-0123456789", "beta": "beta-token-0123456789"}
    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("unauthorized requests must not reach retrieval")

    monkeypatch.setattr(RetrievalService, "retrieve", forbidden)
    with TestClient(create_app(settings(tmp_path, api_tokens=tokens), PlannedModel())) as client:
        meeting = client.post("/v1/meetings", headers={"X-API-Key": tokens["alpha"]},
            json={"title": "Alpha meeting", "transcript": "甲：预算为 100。"}).json()
        response = client.post("/v1/runs",
            headers={"X-API-Key": tokens["beta"], "X-Workspace-ID": "alpha"},
            json={"meeting_id": meeting["meeting_id"], "question": "预算？"})
        assert response.status_code == 404
        assert "100" not in response.text
    assert calls == []
