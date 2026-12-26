"""Exercise project progression on two independently imported transcripts."""

from concurrent.futures import ThreadPoolExecutor

import pytest

ROOT = "/v1/studio"
PROD = "/v1/product"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def import_meeting(client, pid, text, day, key):
    packet = {"project_id": pid, "title": key, "meeting_date": day, "parts": [{"content": text}]}
    h = client.post(ROOT + "/imports/preview", json=packet).json()["preview_hash"]
    result = client.post(
        ROOT + "/imports", json={**packet, "preview_hash": h, "idempotency_key": key}
    ).json()
    return ROOT + "/meetings/" + result["meeting_id"]


def assign(client, pid, key="立项会", condition=False):
    text = "何一：" + ("如果验收通过，" if condition else "") + "我负责整理产品反馈。"
    path = import_meeting(client, pid, text, "2026-01-08", key)
    original = client.get(path).json()
    plan = {
        "base_revision": 0,
        "source_revision": original["source_revision"],
        "items": [{"owner": "何一", "title": "整理产品反馈", "refs": ["t1"]}],
    }
    h = client.post(path + "/tasks/preview", json=plan).json()["preview_hash"]
    result = client.post(
        path + "/tasks", json={**plan, "preview_hash": h, "decision": "approve"}
    ).json()
    return result["task_ids"][0]


@pytest.fixture
def project(client):
    return client.post(PROD + "/projects", json={"name": "连续验收"}).json()["project_id"]


def progress(doc):
    lead = doc["followups"][0]
    return {
        "base_revision": doc["revision"],
        "source_revision": doc["source_revision"],
        "task_id": lead["task_id"],
        "task_version": lead["task_version"],
        "decision": "confirm",
        "preview_hash": lead["preview_hash"],
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("整理产品反馈已经完成。", "completed"),
        ("整理产品反馈进行中。", "in_progress"),
        ("整理产品反馈卡在交接环节。", "blocked"),
        ("整理产品反馈还没有完成。", None),
        ("整理产品反馈已经完成了吗？", None),
        ("我希望整理产品反馈明天完成。", None),
        ("我已经完成了采购表。整理产品反馈暂时没有做。", None),
        ("我已经完成了采购表。接下来讨论整理产品反馈。", None),
        ("整理产品反馈正在推进。\n王一：整理产品反馈已经完成。", None),
    ],
)
def test_followup_never_mutates_without_exact_confirmation(client, project, text, expected):
    tid = assign(client, project)
    path = import_meeting(client, project, "何一：" + text, "2026-01-15", "第二周")
    doc = client.get(path).json()
    lead = doc["followups"][0]
    assert lead["task_id"] == tid and lead["suggested"] == expected
    tasks = client.get(PROD + "/tasks").json()
    assert len(tasks) == 1 and tasks[0]["version"] == 1 and tasks[0]["status"] == "open"
    if expected is None:
        assert "preview_hash" not in lead
        return
    payload = progress(doc)
    assert client.post(path + "/followups", json=payload, headers=OTHER).status_code == 404
    assert client.post(path + "/followups", json={**payload, "task_version": 0}).status_code == 422
    assert (
        client.post(path + "/followups", json={**payload, "preview_hash": "e" * 64}).status_code
        == 409
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        receipts = list(
            pool.map(lambda _: client.post(path + "/followups", json=payload).json(), range(4))
        )
    assert sum(not r["replayed"] for r in receipts) == 1
    task = client.get(PROD + "/tasks/" + tid).json()
    assert task["version"] == 2 and task["status"] == expected
    assert task["approved"]["status"] == "open"
    assert len(task["history"]) == 1
    detail = client.get(ROOT + "/tasks/" + tid).json()
    assert detail["history"][-1]["followup"]["text"] == text
    assert client.get(ROOT + "/tasks/" + tid, headers=OTHER).status_code == 404
    after = client.get(path).json()
    assert not after["followups"] and after["applied"][0]["task_id"] == tid


def test_old_meeting_or_other_project_cannot_update_task(client, project):
    assign(client, project)
    other = client.post(PROD + "/projects", json={"name": "另一个"}).json()["project_id"]
    for pid, day in ((project, "2026-01-05"), (other, "2026-02-12")):
        url = import_meeting(client, pid, "整理产品反馈已经完成。", day, day)
        assert client.get(url).json()["followups"] == []


def test_duplicate_or_undated_and_unmet_conditions_are_manual_only(client, project):
    assign(client, project, condition=True)
    early = import_meeting(client, project, "整理产品反馈已经完成。", None, "无日期")
    assert client.get(early).json()["followups"][0]["issue"] == "check_dates"
    path = import_meeting(client, project, "整理产品反馈已经完成。", "2026-01-15", "第二周")
    assert client.get(path).json()["followups"][0]["issue"] == "blocked"
    assign(client, project, key="另一项")
    leads = client.get(path).json()["followups"]
    assert len(leads) == 2 and all(t["issue"] == "ambiguous" and not t["suggested"] for t in leads)


def test_concurrent_edit_invalidates_prior_suggestion(client, project):
    tid = assign(client, project)
    path = import_meeting(client, project, "整理产品反馈已经完成。", "2026-02-01", "周会")
    plan = progress(client.get(path).json())
    client.patch(
        PROD + "/tasks/" + tid,
        json={"base_version": 1, "patch": {"owner": "陈悦"}, "reason": "调整"},
    )
    assert client.post(path + "/followups", json=plan).status_code == 409
    assert client.get(PROD + "/tasks/" + tid).json()["status"] == "open"


@pytest.mark.parametrize(
    "reply,status",
    [
        ("何一：完成了。", "completed"),
        ("何一：我已经交付了！", "completed"),
        ("何一：正在推进。", "in_progress"),
        ("何一：遇到阻塞。", "blocked"),
        ("周乔：完成了。", None),
        ("何一：已经完成了吗？", None),
        ("何一：我提交了，但还没通过。", None),
        ("何一：采购方案已经完成了。", None),
    ],
)
def test_progress_reply_is_a_scoped_confirmation_not_an_implicit_write(
    client, project, reply, status
):
    tid = assign(client, project)
    path = import_meeting(
        client, project, "周乔：整理产品反馈完成了吗？\n" + reply, "2026-01-15", "进度"
    )
    doc = client.get(path).json()
    lead = doc["followups"][0]
    assert lead["refs"] == ["t1", "t2"] and lead["prompt"]["text"] == "整理产品反馈完成了吗？"
    assert lead["suggested"] == status
    assert client.get(PROD + "/tasks/" + tid).json()["version"] == 1
    if not status:
        assert "preview_hash" not in lead and lead["issue"] == "check_reply"
        return
    plan = progress(doc)
    receipt = client.post(path + "/followups", json=plan).json()
    assert receipt["refs"] == ["t1", "t2"] and receipt["status"] == status
    assert client.post(path + "/followups", json=plan).json()["replayed"]
    detail = client.get(ROOT + "/tasks/" + tid).json()["history"][-1]["followup"]
    assert detail["prompt"]["text"] == "整理产品反馈完成了吗？"
    assert detail["refs"] == ["t1", "t2"] and detail["text"] == reply.split("：")[1]


@pytest.mark.parametrize(
    "contents",
    [
        ["[09:01:00] 主持：整理产品反馈完成了吗？\n[09:03:00] 何一：完成了。"],
        ["主持：整理产品反馈完成了吗？", "何一：完成了。"],
        ["主持：整理产品反馈完成了吗？\n何一：#action update ticket\n何一：完成了。"],
    ],
)
def test_reply_never_crosses_time_file_or_explicit_topic_breaks(client, project, contents):
    assign(client, project)
    data = {
        "title": "风险核对",
        "project_id": project,
        "meeting_date": "2026-01-15",
        "parts": [{"content": s} for s in contents],
    }
    preview = client.post(ROOT + "/imports/preview", json=data).json()
    mid = client.post(
        ROOT + "/imports",
        json={**data, "preview_hash": preview["preview_hash"], "idempotency_key": "next"},
    ).json()["meeting_id"]
    lead = client.get(ROOT + "/meetings/" + mid).json()["followups"][0]
    assert lead["refs"] == ["t1"] and "preview_hash" not in lead


def test_unrelated_owner_quote_cannot_suggest_their_task_is_done(client, project):
    assign(client, project)
    path = import_meeting(
        client, project, "主持：> 周乔 整理产品反馈\n何一：done", "2026-01-15", "核对"
    )
    lead = client.get(path).json()["followups"][0]
    assert lead["issue"] == "check_reply" and not lead["suggested"]
