"""Hierarchy, filtering and metadata contracts through the production API path."""

import json
from collections import Counter

import httpx
from fastapi.testclient import TestClient
from langchain_openai import ChatOpenAI

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import DeepSeekModel, FakeModel, ModelError
from meeting_agent.schemas import RunRequest

TOKENS = {"alpha": "alpha-secret-0123456789", "beta": "beta-secret-0123456789"}
ALPHA = {"X-API-Key": TOKENS["alpha"]}
BETA = {"X-API-Key": TOKENS["beta"], "X-Workspace-ID": "alpha"}


def meeting_payload(*, prefix="alpha"):
    # Names, topics and timestamps exist only in source metadata, not the text.
    lines = ["产品发布负责人安排已经确定。\n", "确认这一发布安排，验收后执行。\n", "招聘预算审核暂定下月进行。\n"]
    offset, segments = 0, []
    for index, text in enumerate(lines):
        segments.append({"char_start": offset, "char_end": offset + len(text),
                         "speaker": f"{prefix}-speaker-{index}",
                         "topic": f"{prefix}-release" if index < 2 else f"{prefix}-hiring",
                         "timestamp_start": index * 40, "timestamp_end": index * 40 + 20})
        offset += len(text)
    return {"title": "Structured metadata meeting", "transcript": "".join(lines), "segments": segments}


def filters():
    return {"speaker": "alpha-speaker-0", "topic": "alpha-release",
            "timestamp_start": 0, "timestamp_end": 20}


class RecordingModel(FakeModel):
    def __init__(self, *, fail_plan=False):
        self.calls = Counter()
        self.payloads = []
        self.fail_plan = fail_plan

    def complete(self, stage, payload):
        self.calls[stage] += 1
        self.payloads.append((stage, payload))
        if stage == "plan" and self.fail_plan:
            self.fail_plan = False
            raise ModelError("fixture failure before retrieval", {"provider": "fake"})
        return super().complete(stage, payload)


def test_hierarchy_route_uses_production_defaults_and_scopes_metadata(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, provider="fake", api_tokens=TOKENS)
    assert settings.retrieval_structure == "parent_child"
    assert settings.child_chunking == "semantic"
    assert settings.parent_chunking == "topic"
    with TestClient(create_app(settings, FakeModel())) as client:
        alpha = client.post("/v1/meetings", json=meeting_payload(), headers=ALPHA).json()
        beta = client.post("/v1/meetings", json=meeting_payload(prefix="beta"), headers=BETA).json()
        path = f"/v1/meetings/{alpha['meeting_id']}/hierarchy"
        assert client.get(path).status_code == 401
        denied = client.get(path, headers=BETA)
        assert denied.status_code == 404
        assert "alpha-speaker" not in denied.text
        hierarchy = client.get(path, headers=ALPHA).json()
        assert len(hierarchy["children"]) == 3
        assert len(hierarchy["parents"]) == 2
        assert hierarchy["parents"][0]["speakers"] == ["alpha-speaker-0", "alpha-speaker-1"]
        assert hierarchy["parents"][0]["topic"] == "alpha-release"
        assert hierarchy["parents"][0]["timestamp_start"] == 0
        assert hierarchy["parents"][0]["timestamp_end"] == 60
        assert "".join(chunk["text"] for chunk in hierarchy["children"]) == alpha["transcript"]
        for chunk in [*hierarchy["children"], *hierarchy["parents"]]:
            assert chunk["meeting_id"] == alpha["meeting_id"]
            assert alpha["transcript"][chunk["char_start"]:chunk["char_end"]] == chunk["text"]
        beta_hierarchy = client.get(f"/v1/meetings/{beta['meeting_id']}/hierarchy", headers=BETA).json()
        assert "alpha-" not in json.dumps(beta_hierarchy)
        assert "beta-" not in json.dumps(hierarchy)


def test_filtered_post_run_survives_restart_and_checkpoint_retry(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, provider="fake", api_tokens=TOKENS)
    failing = RecordingModel(fail_plan=True)
    with TestClient(create_app(settings, failing)) as client:
        meeting = client.post("/v1/meetings", json=meeting_payload(), headers=ALPHA).json()
        client.post("/v1/meetings", json=meeting_payload(prefix="beta"), headers=BETA)
        request = {"meeting_id": meeting["meeting_id"], "question": "发布负责人安排",
                   "retrieval_filters": filters(), "idempotency_key": "metadata-retry"}
        failed = client.post("/v1/runs", json=request, headers=ALPHA).json()
        assert failed["status"] == "failed"
        assert failed["retrieval_filters"] == filters()
        state = client.app.state.workflow.graph.get_state(
            client.app.state.workflow._config("alpha", failed["run_id"]),
        ).values
        assert state["retrieval_filters"] == filters()
        assert client.post("/v1/runs", json=request, headers=ALPHA).json()["run_id"] == failed["run_id"]
        changed = request | {"retrieval_filters": {"speaker": "alpha-speaker-1"}}
        assert client.post("/v1/runs", json=changed, headers=ALPHA).status_code == 409
    model = RecordingModel()
    with TestClient(create_app(settings, model)) as reopened:
        path = f"/v1/runs/{failed['run_id']}"
        for suffix in ["", "/events"]:
            assert reopened.get(path + suffix, headers=BETA).status_code == 404
        assert reopened.post(path + "/retry", headers=BETA).status_code == 404
        run = reopened.post(path + "/retry", headers=ALPHA).json()
        assert run["status"] == "completed", run
        assert run["run_id"] == failed["run_id"]
        assert run["retrieval_filters"] == filters()
        diagnostics = run["result"]["retrieval_diagnostics"]
        assert diagnostics["profile"] == "controlled_parent_child"
        assert diagnostics["filters"] == filters()
        assert diagnostics["eligible_child_count"] == 1
        evidence = run["result"]["evidence"]
        assert len(evidence) == 1
        assert evidence[0]["topic"] == "alpha-release"
        # A filtered child expands to its same-topic discussion, including replies.
        assert evidence[0]["speakers"] == ["alpha-speaker-0", "alpha-speaker-1"]
        draft_payload = next(payload for stage, payload in model.payloads if stage == "draft")
        assert draft_payload["evidence"] == evidence
        assert "alpha-hiring" not in json.dumps(draft_payload)
        assert "beta-" not in json.dumps(model.payloads)
        assert model.calls == {"plan": 1, "draft": 1}
        assert reopened.get(path, headers=ALPHA).json()["retrieval_filters"] == filters()


def test_retry_without_checkpoint_restores_filters_from_business_store(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, provider="fake", api_tokens=TOKENS)
    with TestClient(create_app(settings, RecordingModel())) as client:
        meeting = client.post("/v1/meetings", json=meeting_payload(), headers=ALPHA).json()
        run, _ = client.app.state.store.create_run("alpha", RunRequest(
            meeting_id=meeting["meeting_id"], question="发布负责人安排", retrieval_filters=filters(),
        ))
        recovered = client.post(f"/v1/runs/{run['run_id']}/retry", headers=ALPHA).json()
        assert recovered["status"] == "completed"
        assert recovered["retrieval_filters"] == filters()
        assert recovered["result"]["retrieval_diagnostics"]["eligible_child_count"] == 1


def test_actual_llm_http_projection_preserves_metadata_only_source_fields(tmp_path):
    seen = []

    def handle(request):
        body = json.loads(request.content)
        messages = body["messages"]
        schema = json.loads(messages[0]["content"].split("\nJSON schema:\n", 1)[1])
        payload = json.loads(messages[1]["content"])
        seen.append((schema["title"], payload, messages[0]["content"]))
        if schema["title"] == "Plan":
            output = {"queries": ["发布负责人安排"], "rationale": "Find release evidence."}
        elif schema["title"] == "ModelDraft":
            output = {"response": {"kind": "answer"}, "answer": [{
                "text": "产品发布负责人安排已经确定。",
                "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
            }]}
        else:
            output = {"assessment": "complete", "missing_aspects": [], "issues": [],
                      "rationale": "Fixture review."}
        return httpx.Response(200, json={
            "id": "fixture", "object": "chat.completion", "created": 0, "model": "fixture",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(output)},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        })

    settings = Settings(_env_file=None, data_dir=tmp_path, provider="deepseek", api_key="fixture-only",
                        api_tokens=TOKENS)
    model = DeepSeekModel(settings)
    params = model.client.bound.model_dump(exclude={"client", "async_client", "root_client", "root_async_client"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        model.client = ChatOpenAI(**params, api_key="fixture-only", http_client=transport).bind(**model.client.kwargs)
        with TestClient(create_app(settings, model)) as client:
            meeting = client.post("/v1/meetings", json=meeting_payload(), headers=ALPHA).json()
            client.post("/v1/meetings", json=meeting_payload(prefix="beta"), headers=BETA)
            response = client.post("/v1/runs", headers=ALPHA, json={
                "meeting_id": meeting["meeting_id"], "question": "发布负责人安排",
                "retrieval_filters": filters(),
            }).json()
    assert response["status"] == "completed", response
    draft = next(payload for title, payload, _ in seen if title == "ModelDraft")
    assert "evidence" not in draft
    units = draft["evidence_units"]
    metadata = [item for unit in units for item in unit["source_metadata"]]
    assert {item["speaker"] for item in metadata} == {"alpha-speaker-0", "alpha-speaker-1"}
    assert {item["topic"] for item in metadata} == {"alpha-release"}
    assert [item["timestamp_start"] for item in metadata] == [0, 40]
    assert all(item["timestamp_basis"] == "source_segment_recording_seconds" for item in metadata)
    assert all("alpha-speaker" not in unit["quote"] for unit in units)
    assert "beta-" not in json.dumps(seen)
    assert "alpha-hiring" not in json.dumps(seen)
    prompt = next(prompt for title, _, prompt in seen if title == "ModelDraft")
    assert "不是 quote 的精确起止时间" in prompt
