import json

import pytest
from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel

TOKENS = {"alpha": "alpha-secret-0123456789", "beta": "beta-secret-0123456789"}
HEADERS = {"X-API-Key": TOKENS["alpha"]}
MEETING = {"title": "API测试", "meeting_date": "2026-09-10",
           "transcript": "[10:00] 主持人：行动：补充检索用例；负责人：李明；截止：9月13日。"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path, api_tokens=TOKENS)
    with TestClient(create_app(settings, FakeModel())) as client:
        yield client


def test_end_to_end_approval_idempotency_and_event_replay(client):
    meeting = client.post("/v1/meetings", json=MEETING, headers=HEADERS).json()
    assert client.get("/v1/tasks", headers=HEADERS).json() == []
    payload = {"meeting_id": meeting["meeting_id"], "question": "确认行动负责人截止时间",
               "mode": "actions", "idempotency_key": "same-request"}
    first = client.post("/v1/runs", json=payload, headers=HEADERS).json()
    assert first["status"] == "awaiting_approval", first
    assert client.get("/v1/tasks", headers=HEADERS).json() == []
    repeated = client.post("/v1/runs", json=payload, headers=HEADERS).json()
    assert repeated["run_id"] == first["run_id"]
    assert client.post("/v1/runs", json=payload | {"question": "改变问题"}, headers=HEADERS).status_code == 409
    path = f"/v1/runs/{first['run_id']}/approval"
    assert client.post(path, json={"proposal_hash": "0" * 64, "decision": "approve"}, headers=HEADERS).status_code == 409
    decision = {"proposal_hash": first["result"]["proposal_hash"], "decision": "approve"}
    approved = client.post(path, json=decision, headers=HEADERS).json()
    assert approved["status"] == "completed"
    assert client.post(path, json=decision, headers=HEADERS).json()["status"] == "completed"
    assert len(client.get("/v1/tasks", headers=HEADERS).json()) == 1
    assert client.post(path, json=decision | {"decision": "reject"}, headers=HEADERS).status_code == 409
    stream = client.get(f"/v1/runs/{first['run_id']}/events", headers=HEADERS)
    assert stream.headers["content-type"].startswith("text/event-stream")
    ids = [int(line[4:]) for line in stream.text.splitlines() if line.startswith("id: ")]
    assert ids == sorted(set(ids)) and ids
    resumed = client.get(f"/v1/runs/{first['run_id']}/events",
                         headers=HEADERS | {"Last-Event-ID": str(ids[-1])})
    assert resumed.text == ""


def test_server_side_scope_cannot_be_selected_by_the_model_or_client(client):
    assert client.get("/v1/meetings").status_code == 401
    meeting = client.post("/v1/meetings", json=MEETING, headers=HEADERS).json()
    beta = {"X-API-Key": TOKENS["beta"], "X-Workspace-ID": "alpha"}
    assert client.get(f"/v1/meetings/{meeting['meeting_id']}", headers=beta).status_code == 404
    assert client.get(f"/v1/meetings/{meeting['meeting_id']}/chunks", headers=beta).status_code == 404
    assert client.post("/v1/runs", json={"meeting_id": meeting["meeting_id"], "question": "读取"}, headers=beta).status_code == 404
    run = client.post("/v1/runs", json={"meeting_id": meeting["meeting_id"], "question": "负责人"}, headers=HEADERS).json()
    for suffix in ["", "/events"]:
        assert client.get(f"/v1/runs/{run['run_id']}{suffix}", headers=beta).status_code == 404


def test_request_validation_redacts_inputs_and_bounds_body(client):
    secret_input = "confidential-transcript"
    response = client.post("/v1/meetings", json=MEETING | {"meeting_date": secret_input}, headers=HEADERS)
    assert response.status_code == 422
    assert secret_input not in response.text
    large = json.dumps(MEETING | {"transcript": "中" * 200_001}, ensure_ascii=False)
    assert client.post("/v1/meetings", content=large, headers=HEADERS | {"Content-Type": "application/json"}).status_code == 422
    huge = b"a" * 1_000_001
    assert client.post("/v1/meetings", content=huge, headers=HEADERS).status_code == 413


def test_local_mode_rejects_remote_peers(tmp_path):
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path, api_tokens={})
    with TestClient(create_app(settings, FakeModel()), client=("192.0.2.1", 12345)) as client:
        assert client.get("/v1/meetings").status_code == 403


def test_non_ascii_api_key_returns_unauthorized_instead_of_500(client):
    response = client.get("/v1/meetings", headers={b"X-API-Key": b"\xff" * 16})
    assert response.status_code == 401


@pytest.mark.parametrize("cursor", ["-1", str(2**64), "not-an-integer"])
def test_event_cursors_reject_invalid_or_out_of_range_values(client, cursor):
    meeting = client.post("/v1/meetings", json=MEETING, headers=HEADERS).json()
    run = client.post("/v1/runs", json={"meeting_id": meeting["meeting_id"], "question": "负责人"}, headers=HEADERS).json()
    path = f"/v1/runs/{run['run_id']}/events"
    assert client.get(path, params={"after": cursor}, headers=HEADERS).status_code == 422
    assert client.get(path, headers=HEADERS | {"Last-Event-ID": cursor}).status_code == 422
