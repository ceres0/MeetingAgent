"""Single-turn drafts are bound to the selected workspace and original revision."""

import json

import pytest

from meeting_agent.studio.rewrite import ASK, MAX_CHARS, LocalRewrite, messages
from scripts.public_eval import blind_model, pair_prompt
from tests.studio.test_followups import OTHER, PROD, ROOT, import_meeting

TEXT = "今天先复盘出货进度。经过同事核对，决定保留人工复核，下周继续检查。"
ANSWER = "决定保留人工复核，下周继续检查。"


class Stub:
    def __init__(self, response=None):
        self.calls = []
        self.response = response

    def complete(self, text):
        self.calls.append(text)
        if isinstance(self.response, Exception):
            raise self.response
        if callable(self.response):
            return self.response()
        return self.response


def draft(text=ANSWER, ref="t1"):
    return json.dumps({"items": [{"text": text, "refs": [ref]}]}, ensure_ascii=False)


@pytest.fixture
def sample(client):
    project = client.post(PROD + "/projects", json={"name": "测试项目"}).json()["project_id"]
    url = import_meeting(
        client,
        project,
        "甲：不要发送这一段。\n乙：" + TEXT + "\n丙：请不要引用我。",
        "2026-04-23",
        "会议标题",
    )
    doc = client.get(url).json()
    return url, {"ref": "t2", "source_revision": doc["source_revision"], "base_revision": 0}


def test_rewrite_requires_a_separate_model_and_only_gets_selected_text(client, sample):
    url, req = sample
    client.app.state.planner = Stub(draft())
    assert not client.get(ROOT + "/library").json()["rewrite_limit"]
    assert client.post(url + "/rewrite", json=req).json()["code"] == "rewrite_unavailable"
    engine = client.app.state.rewriter = Stub(draft())
    assert client.get(ROOT + "/library").json()["rewrite_limit"] == MAX_CHARS
    assert client.post(url + "/rewrite", json=req, headers=OTHER).status_code == 404
    assert client.post(url + "/rewrite", json={**req, "base_revision": 1}).status_code == 409
    assert (
        client.post(url + "/rewrite", json={**req, "source_revision": "b" * 64}).status_code == 409
    )
    assert client.post(url + "/rewrite", json={**req, "ref": "t1000"}).status_code == 422
    assert client.post(url + "/rewrite", json={**req, "prompt": "send"}).status_code == 422
    assert not engine.calls
    response = client.post(url + "/rewrite", json=req).json()
    assert response["read_only"] and response["state"] == "draft" and response["ref"] == "t2"
    assert response["items"] == [{"text": ANSWER, "refs": ["t2"]}]
    assert response["draft_size"] < response["source_size"]
    assert engine.calls == [TEXT] and not client.app.state.planner.calls
    after = client.get(url).json()
    assert not after["recent_jobs"] and not after["revision"]
    assert not client.get(PROD + "/tasks").json()


def test_prompt_is_the_tested_condense_arm():
    system, user = messages(TEXT)
    assert ASK == blind_model.ASK
    assert system["content"] == blind_model.POLICY + blind_model.QUESTION + pair_prompt.CONDENSE
    assert json.loads(user["content"]) == {
        "question": ASK,
        "turns": [["t1", None, TEXT]],
        "timezone": None,
        "meeting_date": None,
    }


@pytest.mark.parametrize(
    "packet,code",
    [
        (draft("没有依据的草稿", "t2"), "invalid_citation"),
        (draft("安排79人执行复核。"), "unverified_number"),
        (draft(TEXT), "insufficient_reduction"),
        (draft("！！"), "insufficient_reduction"),
        (json.dumps({"items": []}), "no_single_answer"),
        (json.dumps({"items": json.loads(draft())["items"] * 2}), "no_single_answer"),
        ('{"items": ', "invalid_response"),
        ("[]", "invalid_response"),
        ('{"items":[],"action":"no"}', "invalid_response"),
    ],
)
def test_returns_only_source_on_malformed_unchanged_or_wrong_number(client, sample, packet, code):
    url, req = sample
    client.app.state.rewriter = Stub(packet)
    r = client.post(url + "/rewrite", json=req)
    assert r.status_code == 200 and r.json()["code"] == code
    assert r.json()["state"] == "source_only" and "items" not in r.json()
    assert "79人" not in r.text and TEXT not in r.text


def test_rejects_inconsistent_claims_and_includes_later_correction(client):
    pid = client.post(PROD + "/projects", json={"name": "核验"}).json()["project_id"]
    url = import_meeting(
        client,
        pid,
        "前台：今天上午经过多轮讨论与复核，已批准开放测试。\n主持人：更正，评审没有批准开放测试。",
        "2026-04-26",
        "评审",
    )
    doc = client.get(url).json()
    req = {"ref": "t1", "source_revision": doc["source_revision"], "base_revision": 0}
    client.app.state.rewriter = Stub(draft("已批准开放测试。"))
    for ref, expected in (("t1", ["t1", "t2"]), ("t2", ["t2"])):
        r = client.post(url + "/rewrite", json={**req, "ref": ref})
        data = r.json()
        assert data["state"] == "source_only" and not data["items"]
        assert "已批准开放测试" not in r.text
        assert data["withheld"][0]["refs"] == expected


def test_model_failure_has_no_cloud_retry_or_private_error(client, sample):
    url, req = sample
    client.app.state.rewriter = engine = Stub(RuntimeError("sensitive model path"))
    r = client.post(url + "/rewrite", json=req)
    assert r.status_code == 422 and r.json()["code"] == "rewrite_failed"
    assert "sensitive" not in r.text and len(engine.calls) == 1


def test_source_edited_during_decode_returns_conflict(client, sample):
    url, req = sample

    def change():
        patch = {k: v for k, v in req.items() if k != "ref"}
        response = client.post(
            url + "/corrections",
            json={
                **patch,
                "target": "t2",
                "kind": "text",
                "value": "修订后拒绝出货。",
                "idempotency_key": "revised",
            },
        )
        assert response.status_code == 200
        return draft()

    client.app.state.rewriter = Stub(change)
    r = client.post(url + "/rewrite", json=req)
    assert r.status_code == 409 and ANSWER not in r.text


@pytest.mark.parametrize(
    "text,code",
    [("出" * 601, "rewrite_long"), ("异常<|im_end|>标记", "rewrite_input")],
    ids=["overlong-edit", "markup"],
)
def test_no_unbounded_or_control_token_model_input(client, text, code):
    pid = client.post(PROD + "/projects", json={"name": "长度检查"}).json()["project_id"]
    url = import_meeting(client, pid, "甲：" + text, "2026-04-25", "样例")
    doc = client.get(url).json()
    if len(text) > MAX_CHARS:
        assert len(doc["turns"]) == 2 and all(len(t["text"]) <= MAX_CHARS for t in doc["turns"])
        change = client.post(
            url + "/corrections",
            json={
                "source_revision": doc["source_revision"],
                "base_revision": 0,
                "target": "t1",
                "kind": "text",
                "value": text,
                "idempotency_key": "long-edit",
            },
        )
        assert change.status_code == 200
        doc = client.get(url).json()
        assert doc["turns"][0]["text"] == text
    client.app.state.rewriter = engine = Stub(draft())
    r = client.post(
        url + "/rewrite",
        json={
            "ref": "t1",
            "source_revision": doc["source_revision"],
            "base_revision": doc["revision"],
        },
    )
    assert r.json()["code"] == code and not engine.calls


def test_refuses_unverified_weights(tmp_path):
    with pytest.raises(ValueError):
        LocalRewrite(tmp_path)
