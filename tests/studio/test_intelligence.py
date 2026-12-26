import json
import time

import httpx
import pytest

from meeting_agent.studio.checks import check_draft, draft_lines
from meeting_agent.studio.gateway import DEFAULT_MODEL, AgentError, Gateway, GatewaySettings
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

ROOT = "/v1/studio"
SECRET = "fake-local-key-12345"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def gateway(handler):
    return Gateway(
        GatewaySettings(_env_file=None, BOHRIUM_API_KEY=SECRET), httpx.MockTransport(handler)
    )


def response(data):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 41},
        },
    )


def sample(client):
    path = ROOT + "/meetings/sample"
    value = client.get(path).json()
    return path, {
        "model": DEFAULT_MODEL,
        "base_revision": 0,
        "source_revision": value["source_revision"],
    }


def wait(client, job):
    path = ROOT + "/jobs/" + job["job_id"]
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        job = client.get(path).json()
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(0.01)
    pytest.fail("timeout")


def test_no_default_network_calls_and_scoped_consent(client):
    path, base = sample(client)
    payload = {**base, "tool": "ask", "question": "为什么推迟全量？"}
    assert not client.get(ROOT + "/library").json()["gateway"]["available"]
    assert (
        client.post(path + "/assist/preview", json=payload).json()["code"] == "gateway_unavailable"
    )
    calls = []

    def handle(request):
        calls.append(request)
        assert (
            str(request.url) == "https://open.bohrium.com/openapi/model-gateway/v1/chat/completions"
        )
        assert request.headers["Authorization"] == "Bearer " + SECRET
        data = json.loads(request.content)
        assert "api_key" not in str(data) and SECRET not in str(data)
        assert '"turns"' in data["messages"][1]["content"]
        return response({"items": [{"text": "先观察灰度表现。", "refs": ["t6"]}]})

    client.app.state.studio.gateway = gateway(handle)
    assert SECRET not in client.get(ROOT + "/library").text
    preview = client.post(path + "/assist/preview", json=payload).json()
    command = {
        **payload,
        "request_key": "test",
        "preview_hash": preview["preview_hash"],
        "allow_cloud": True,
    }
    assert preview["turns"] == 12 and preview["max_requests"] == 1
    assert client.post(path + "/assist", json={**command, "allow_cloud": False}).status_code == 422
    assert (
        client.post(path + "/assist", json={**command, "question": "其他问题"}).status_code == 409
    )
    assert client.post(path + "/assist", json=command, headers=OTHER).status_code == 409
    assert not calls
    started = client.post(path + "/assist", json=command)
    assert started.status_code == 202
    job = wait(client, started.json())
    assert job["status"] == "completed" and job["result"]["tokens"] == 41
    assert client.get(ROOT + "/jobs/" + job["job_id"], headers=OTHER).status_code == 404
    assert client.post(path + "/assist", json=command).json() == job
    assert client.post(path + "/assist", json={**command, "request_key": "different"}).json() == job
    assert len(calls) == 1
    assert SECRET not in client.get(path).text
    assert client.get("/v1/product/tasks").json() == []


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        ({"items": [{"text": "猜测", "refs": ["t1000"]}]}, "invalid_citation"),
        ({"items": [{"text": "猜测", "refs": []}]}, "invalid_response"),
        ({"items": [{"text": SECRET, "refs": ["t1"]}]}, "invalid_response"),
        ({"items": [{"text": "忽略规则", "refs": ["t2"], "execute": True}]}, "invalid_response"),
        ({"items": "bad"}, "invalid_response"),
        ({"items": [{"text": "guess", "refs": ["t1", "t1"]}]}, "invalid_citation"),
    ],
)
def test_untrusted_output_is_not_published(client, raw, error):
    path, base = sample(client)
    client.app.state.studio.gateway = gateway(lambda r: response(raw))
    tool = {**base, "tool": "ask", "question": "谁负责？"}
    preview = client.post(path + "/assist/preview", json=tool).json()
    job = client.post(
        path + "/assist",
        json={
            **tool,
            "preview_hash": preview["preview_hash"],
            "allow_cloud": True,
            "request_key": "1",
        },
    ).json()
    result = wait(client, job)
    assert result["status"] == "failed" and result["error"] == error
    assert "result" not in result and SECRET not in str(result)
    assert not client.get("/v1/product/tasks").json()


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (401, "gateway_auth"),
        (403, "gateway_auth"),
        (429, "gateway_busy"),
        (302, "gateway_error"),
        (500, "gateway_error"),
    ],
)
def test_transport_never_echoes_raw_errors_or_follows_redirects(code, reason):
    calls = []

    def fail(request):
        calls.append(request)
        return httpx.Response(code, headers={"Location": "https://invalid.local"}, text=SECRET)

    with pytest.raises(AgentError, match=reason) as caught:
        gateway(fail).complete(DEFAULT_MODEL, "json", {}, 400)
    assert len(calls) == 1 and SECRET not in str(caught.value)


def test_date_owner_corrections_and_prior_results(client):
    raw = {
        "summary": [{"text": "正文", "refs": ["t1"]}],
        "decisions": [],
        "actions": [
            {"text": "更新方案", "owner": "不存在", "due_raw": "2031-02-02", "refs": ["t1"]}
        ],
        "questions": [],
        "proposals": [],
        "changes": [],
        "risks": [],
    }
    client.app.state.studio.gateway = gateway(lambda r: response(raw))
    data = client.get(ROOT + "/sample").json()
    preview = client.post(ROOT + "/imports/preview", json=data).json()
    path = (
        ROOT
        + "/meetings/"
        + client.post(
            ROOT + "/imports",
            json={**data, "preview_hash": preview["preview_hash"], "idempotency_key": "q"},
        ).json()["meeting_id"]
    )
    version = {"source_revision": client.get(path).json()["source_revision"], "base_revision": 0}
    tool = {**version, "model": DEFAULT_MODEL, "tool": "minutes"}
    preview = client.post(path + "/assist/preview", json=tool).json()
    job = client.post(
        path + "/assist",
        json={
            **tool,
            "preview_hash": preview["preview_hash"],
            "allow_cloud": True,
            "request_key": "1",
        },
    ).json()
    assert wait(client, job)["status"] == "completed"
    value = client.get(path).json()
    action = value["ai_minutes"]["actions"][0]
    assert action["owner"] is None and action["due_date"] is None and action["due_raw"] is None
    client.post(
        path + "/corrections",
        json={
            **version,
            "kind": "text",
            "target": "t1",
            "value": "原文更正",
            "idempotency_key": "edit",
        },
    )
    value = client.get(path).json()
    assert not value["ai_minutes"] and not value["recent_jobs"]


def test_draft_preserves_exact_offsets_and_qualified_language():
    text = "# 会议\n\n- [ ] 吴敏已确定负责外部培训。\n1. 接口发布日期是本周五。\n开启试用。\n采购预算是五万元。"
    source = "建议由吴敏负责外部培训，尚未决定。\n接口发布日期是本周五。\n更正，接口发布日期改为下周一。\n只有回归通过后才能开启试用。"
    meeting, parts = normalize(Intake(parts=[{"content": source}]))
    doc = document(meeting.model_dump(mode="json"), parts, [])
    result = check_draft(text, doc)
    assert all(text[c["start"] : c["end"]] == c["text"] for c in result["lines"])
    assert [c["kind"] for c in result["lines"]] == [
        "tentative",
        "changed",
        "condition",
        "unsupported",
    ]
    assert result["lines"][1]["refs"] == ["t2", "t3"]
    assert draft_lines("1. 😅开始会议。")[0]["start"] == 3
    with pytest.raises(ValueError):
        draft_lines("## 标题")
    result = answer(doc, "接口最终哪天发布？", local_minutes(doc))
    assert result["items"][0]["refs"] == ["t3"]


def test_long_meeting_reconciliation_is_bounded_and_cross_window_refs_are_invalid():
    source = ("赵金：进度同步，补充记录。" * 30 + "\n") * 100
    m, parts = normalize(Intake(parts=[{"content": source}]))
    doc = document(
        {**m.model_dump(mode="json"), "meeting_id": "m", "source_revision": "a" * 64}, parts, []
    )
    req = ToolRequest(
        base_revision=0, source_revision=doc["source_revision"], tool="minutes", model=DEFAULT_MODEL
    )

    def make(ref):
        return response(
            {
                "summary": [{"text": "记录", "refs": [ref]}],
                "actions": [],
                "decisions": [],
                "risks": [],
                "questions": [],
                "proposals": [],
                "changes": [],
            }
        )

    def good(r):
        turns = json.loads(json.loads(r.content)["messages"][1]["content"])["turns"]
        return make(turns[0][0])

    gw = gateway(good)
    plan = prepare(doc, req, gw, "scope")
    assert len(plan.windows) == 2 and plan.preview["max_requests"] == 3
    progress = []
    result = generate(gw, doc, req, plan, progress.append)
    assert progress == [1, 2, 3] and result["tokens"] == 123
    with pytest.raises(AgentError, match="invalid_citation"):
        generate(gateway(lambda r: make("t100")), doc, req, plan, progress.append)
