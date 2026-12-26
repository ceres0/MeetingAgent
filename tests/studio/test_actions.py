from concurrent.futures import ThreadPoolExecutor

import pytest

from meeting_agent.studio.minutes import action_for

ROOT = "/v1/studio"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def seed(client, raw=None):
    payload = {"parts": [{"content": raw}]} if raw else client.get(ROOT + "/sample").json()
    preview = client.post(ROOT + "/imports/preview", json=payload).json()
    saved = client.post(
        ROOT + "/imports",
        json={**payload, "preview_hash": preview["preview_hash"], "idempotency_key": "example"},
    ).json()
    path = ROOT + "/meetings/" + saved["meeting_id"]
    return path, client.get(path).json()


def version(doc):
    return {"source_revision": doc["source_revision"], "base_revision": doc["revision"]}


def batch(client, path, doc):
    items = [
        {
            "refs": action["refs"],
            "title": action["text"],
            "due_date": action["due_date"],
            "owner": action["owner"],
        }
        for action in doc["minutes"]["actions"]
    ]
    plan = {**version(doc), "items": items}
    preview = client.post(path + "/tasks/preview", json=plan)
    assert preview.status_code == 200, preview.text
    return {**plan, "decision": "approve", "preview_hash": preview.json()["preview_hash"]}


def test_sample_is_read_only_and_questions_are_scoped(client):
    path = ROOT + "/meetings/sample"
    doc = client.get(path).json()
    assert len(doc["turns"]) == 12
    assert len(doc["minutes"]["decisions"]) == 2
    assert doc["minutes"]["proposals"][0]["refs"] == ["t2"]
    assert client.get(ROOT + "/library").json()["meetings"] == []

    def ask(text):
        return client.post(path + "/ask", json={**version(doc), "question": text}).json()

    assert ask("这场会议决定了什么？")["total"] == 2
    assert ask("有哪些风险？")["items"][0]["refs"] == ["t5"]
    assert "周航" in ask("谁负责整理灰度用户清单？")["items"][0]["text"]
    assert ask("周航需要做什么？")["total"] == 1
    assert ask("预算有多少？")["insufficient"]
    assert ask("咖啡厅的负责人是谁？")["insufficient"]
    assert client.get("/v1/product/tasks").json() == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("我来提交报告。", ("郑晓", "提交报告", None)),
        ("请张三负责审核稿件。", ("张三", "审核稿件", None)),
        ("张三会在明天之前提交文档。", ("张三", "提交文档", "2026-12-31")),
        ("下周一前我来发报告。", ("郑晓", "发报告", "2027-01-04")),
        ("行动：检查缓存；负责人：小王；截止：2027-01-02。", ("小王", "检查缓存", "2027-01-02")),
        ("I will send the report by 2027-01-02.", ("郑晓", "send the report", "2027-01-02")),
        ("更正，报告改由陈骁负责，下周一提交。", ("陈骁", "报告", "2027-01-04")),
        ("我负责审核，明天或后天。", ("郑晓", "审核", None)),
        ("我负责验收，周五之前。", ("郑晓", "验收", None)),
        ("我负责更新文档，截止 1月3日。", ("郑晓", "更新文档", None)),
        ("不用你来跟进。", None),
        ("讨论将在未来继续。", None),
        ("能不能让张三来提交？", None),
        ("我建议王明负责交付。", None),
        ("王明已经完成校对。", None),
        ("我们来讨论一下。", None),
    ],
)
def test_natural_commitments(text, expected):
    action = action_for(
        text,
        {"speaker": "郑晓", "id": "t1"},
        {"meeting_date": "2026-12-30", "meeting_timezone": "Asia/Shanghai"},
    )
    assert ((action["owner"], action["text"], action["due_date"]) if action else None) == expected


def test_edits_are_versioned_and_do_not_rewrite_sources_or_existing_tasks(client):
    path, doc = seed(client, "Speaker 1：我负责校对文稿，明天提交。\nSpeaker 1：我来打印资料。")
    assert doc["minutes"]["actions"][0]["owner"] is None
    assert doc["minutes"]["actions"][0]["due_date"] is None
    edit = {
        **version(doc),
        "kind": "alias",
        "target": "Speaker 1",
        "value": "李明",
        "idempotency_key": "c1",
    }
    assert client.post(path + "/corrections", json=edit, headers=OTHER).status_code == 404
    assert client.post(path + "/corrections", json=edit).json() == {"revision": 1}
    assert client.post(path + "/corrections", json=edit).json() == {"revision": 1}
    assert client.post(path + "/corrections", json={**edit, "value": "王欣"}).status_code == 409
    assert (
        client.post(path + "/corrections", json={**edit, "idempotency_key": "c2"}).status_code
        == 409
    )
    revised = client.get(path).json()
    assert revised["speakers"] == {"李明": 2}
    assert revised["turns"][0]["quote"].startswith("Speaker 1")
    payload = batch(client, path, revised)
    created = client.post(path + "/tasks", json=payload).json()
    assert created["created"] == 2
    next_edit = {
        **version(revised),
        "kind": "text",
        "target": "t2",
        "value": "我来更新表格。",
        "idempotency_key": "c2",
    }
    assert client.post(path + "/corrections", json=next_edit).status_code == 200
    corrected = client.get(path).json()
    assert corrected["turns"][1]["edited"]
    assert corrected["minutes"]["actions"][1]["text"] == "更新表格"
    tasks = client.get("/v1/product/tasks").json()
    assert {t["owner"] for t in tasks} == {"李明"}
    assert "打印资料" in {t["title"] for t in tasks}
    assert "打印资料" in client.get("/v1/meetings/" + doc["meeting_id"]).json()["transcript"]
    assert all(t["field_support"]["owner"]["origin"] == "human_override" for t in tasks)


def test_batch_is_immutable_replay_safe_and_scoped(client):
    path, doc = seed(client)
    payload = batch(client, path, doc)
    assert client.get("/v1/product/tasks").json() == []
    url = path + "/tasks"
    assert client.post(url, json=payload, headers=OTHER).status_code == 404
    assert (
        client.post(
            url, json={**payload, "items": [{**payload["items"][0], "owner": "其他人"}]}
        ).status_code
        == 409
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        snapshots = list(pool.map(lambda _: client.post(url, json=payload).json(), range(6)))
    assert sum(not result["replayed"] for result in snapshots) == 1
    assert len({tuple(result["task_ids"]) for result in snapshots}) == 1
    assert len(client.get("/v1/product/tasks").json()) == 3
    assert client.get("/v1/product/tasks", headers=OTHER).json() == []
    assert (
        client.post(
            path + "/corrections",
            json={
                **version(doc),
                "kind": "text",
                "target": "t7",
                "value": "更正内容",
                "idempotency_key": "c2",
            },
        ).status_code
        == 200
    )
    assert client.post(url, json=payload).status_code == 409


def test_atomic_rollback_even_after_task_creation(client, monkeypatch):
    path, doc = seed(client)
    payload = batch(client, path, doc)
    store = client.app.state.store
    original = store.update_run

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated process failure")

    with monkeypatch.context() as patch:
        patch.setattr(store, "update_run", fail)
        with pytest.raises(RuntimeError, match="simulated"):
            client.post(path + "/tasks", json=payload)
    with store._connection() as db:
        for table in [
            "runs",
            "tasks",
            "proposals",
            "proposal_revisions",
            "studio_task_receipts",
            "human_change_events",
        ]:
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert client.post(path + "/tasks", json=payload).json()["created"] == 3


def test_condition_cannot_be_cleared_by_client_and_duplicates_do_not_replace(client):
    path, doc = seed(client, "林悦：如果预算批准，李明负责联系供应商。")
    payload = batch(client, path, doc)
    response = client.post(path + "/tasks", json=payload)
    assert response.json()["created"] == 1
    task = client.get("/v1/product/tasks").json()[0]
    assert task["status"] == "blocked" and task["condition_unresolved"]
    assert (
        client.patch(
            "/v1/product/tasks/" + task["task_id"],
            json={
                "base_version": 1,
                "patch": {"status": "completed"},
                "reason": "忽略条件",
            },
        ).status_code
        == 403
    )
    doc["minutes"]["actions"][0]["owner"] = "小陈"
    different = batch(client, path, doc)
    assert client.post(path + "/tasks", json=different).status_code == 409
    assert len(client.get("/v1/product/tasks").json()) == 1
