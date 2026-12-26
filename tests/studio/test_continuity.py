import json

from meeting_agent.studio.exports import calendar

API = "/v1/studio"
PROD = "/v1/product"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def import_one(client, body, key="source"):
    preview = client.post(API + "/imports/preview", json=body).json()
    result = client.post(
        API + "/imports",
        json={**body, "preview_hash": preview["preview_hash"], "idempotency_key": key},
    )
    path = API + "/meetings/" + result.json()["meeting_id"]
    return path, client.get(path).json()


def version(doc):
    return {"source_revision": doc["source_revision"], "base_revision": doc["revision"]}


def test_continuity_uses_scope_time_and_corrected_turns(client):
    project = client.post(PROD + "/projects", json={"name": "新平台"}).json()["project_id"]
    source = {
        "title": "首轮",
        "meeting_date": "2026-01-08",
        "project_id": project,
        "parts": [{"content": "周航：最终决定采用旧首页。\n李明：我来更新文档。"}],
    }
    path, doc = import_one(client, source)
    later = {
        **source,
        "title": "复盘",
        "meeting_date": "2026-01-10",
        "parts": [{"content": "林悦：更正，首页改为搜索优先。"}],
    }
    path2, doc2 = import_one(client, later, "two")
    _, outside = import_one(client, {"parts": [{"content": "预算保密策略"}]}, "outside")
    agenda = {"project_id": project, "topics": ["首页", "采购预算"]}
    a = client.post(API + "/brief", json=agenda).json()
    assert [m["title"] for m in a["meetings"]] == ["复盘", "首轮"]
    assert a["topics"][0]["evidence"][0]["kind"] == "changes"
    assert not a["topics"][1]["evidence"] and "采购预算" in a["prompts"][-1]["text"]
    assert "预算保密策略" not in str(a)
    assert (
        client.post(
            API + "/brief", json={**agenda, "meeting_ids": [outside["meeting_id"]]}
        ).status_code
        == 404
    )
    assert client.post(API + "/brief", json=agenda, headers=OTHER).status_code == 404
    assert client.post(API + "/brief", json={**agenda, "timezone": "invalid"}).status_code == 422
    assert (
        client.post(
            path2 + "/corrections",
            json={
                **version(doc2),
                "kind": "text",
                "target": "t1",
                "value": "更正，首页改为视频优先。",
                "idempotency_key": "cor",
            },
        ).status_code
        == 200
    )
    search = {"query": "视频", "project_id": project}
    assert client.post(API + "/search", json=search).json()["meetings"][0]["hits"][0]["edited"]
    assert client.post(API + "/search", json=search, headers=OTHER).status_code == 404
    assert client.patch(path2 + "/flags", json={"archived": True}).json()["archived"]
    assert client.post(API + "/search", json=search).json()["meetings"] == []
    assert client.post(API + "/brief", json=agenda).json()["total"] == 1
    client.patch(path2 + "/flags", json={"archived": False, "pinned": True})
    assert len(client.post(API + "/search", json=search).json()["meetings"]) == 1
    assert client.patch(path2 + "/flags", json={"pinned": False}, headers=OTHER).status_code == 404
    assert client.get(path).json()["source_revision"] == doc["source_revision"]


def test_export_opt_ins_contact_masking_and_independent_clocks(client):
    cue = "1\n00:00:00,450 --> 00:00:02,660\n小王：最终决定保留反馈邮箱 hello@example.test 和 13912345678。"
    path, doc = import_one(client, {"parts": [{"content": cue, "format": "srt"}] * 2})
    assert (
        client.post(
            path + "/corrections",
            json={
                **version(doc),
                "kind": "memo",
                "target": "meeting",
                "value": "PERSONAL",
                "idempotency_key": "save",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(path + "/export", json={**version(doc), "format": "markdown"}).status_code
        == 409
    )
    doc = client.get(path).json()
    url = path + "/export"

    def export(fmt, **flags):
        r = client.post(url, json={**version(doc), "format": fmt, **flags})
        assert r.status_code == 200, r.text
        return r.json()["content"]

    assert client.post(url, json={**version(doc), "format": "vtt"}).status_code == 409
    assert client.post(url, json={**version(doc), "format": "calendar"}).status_code == 409
    assert (
        client.post(url, json={**version(doc), "format": "markdown"}, headers=OTHER).status_code
        == 404
    )
    assert "PERSONAL" not in export("markdown")
    redacted = export("markdown", include_memo=True, include_evidence=True, redact_contacts=True)
    assert "PERSONAL" in redacted and "引用发言" in redacted
    assert "hello@" not in redacted and "13912345678" not in redacted
    assert "hello@example.test" in export("text")
    assert export("vtt", part=1).startswith("WEBVTT\n\n1\n00:00:00.450 --> 00:00:02.660")
    structured = export("json", part=0)
    assert len(json.loads(structured)["turns"]) == 1
    assert (
        client.post(
            API + "/imports/preview", json={"parts": [{"content": structured, "format": "json"}]}
        ).json()["timed"]
        == 1
    )


def test_calendar_all_day_folding_and_no_injection():
    task = {
        "task_id": "t_1",
        "version": 3,
        "due_date": "2026-12-30",
        "owner": "小王",
        "status": "open",
        "title": "检查会议记录" * 18 + "\r\nATTACH:bad",
        "meeting_title": "说明,测试;A",
    }
    result, n = calendar(
        [
            task,
            {**task, "status": "completed"},
            {**task, "due_date": None},
            {**task, "status": "cancelled"},
        ]
    )
    assert n == 1 and "DTSTART;VALUE=DATE:20261230" in result
    assert len([x for x in result.splitlines() if x == "BEGIN:VEVENT"]) == 1
    assert "\nATTACH" not in result and "说明\\,测试\\;A" in result
    assert all(len(line.encode()) <= 75 for line in result.splitlines())


def test_origin_and_client_entry(client):
    assert "/web/studio/main.js" in client.get("/").text
    assert "/web/app.js" in client.get("/classic").text
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
    assert (
        client.post(
            API + "/search", json={"query": "x"}, headers={"Origin": "https://untrusted.test"}
        ).status_code
        == 403
    )
    assert client.get(API + "/library", headers={"X-API-Key": "bad"}).status_code == 401


def test_local_service_checks_host_and_origin_before_read_or_mutation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from meeting_agent.api import create_app
    from meeting_agent.config import Settings

    monkeypatch.chdir(tmp_path)
    app = create_app(
        Settings(_env_file=None, provider="fake", data_dir=tmp_path, api_tokens={}), offline=True
    )
    with TestClient(app) as c:
        assert c.get(API + "/library", headers={"host": "untrusted.example"}).status_code == 403
        assert c.get(API + "/library", headers={"host": "localhost:8000"}).status_code == 200
        assert c.get(API + "/library", headers={"host": "[::1]:8000"}).status_code == 200
        assert (
            c.post(
                PROD + "/projects", headers={"origin": "null"}, json={"name": "wrong"}
            ).status_code
            == 403
        )
        assert c.get(PROD + "/projects").json() == []


def test_markdown_redaction_masks_full_address_before_escaping(client):
    path, doc = import_one(
        client, {"parts": [{"content": "林悦：最终决定把反馈交给 alias_name@example.test。"}]}
    )
    r = client.post(
        path + "/export",
        json={
            **version(doc),
            "format": "markdown",
            "redact_contacts": True,
            "include_evidence": True,
        },
    )
    assert r.status_code == 200
    assert "alias" not in r.json()["content"] and "example.test" not in r.json()["content"]
