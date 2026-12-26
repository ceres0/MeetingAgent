import json

from meeting_agent.studio.comparison import compare_actions
from meeting_agent.studio.intelligence import _minutes
from meeting_agent.studio.minutes import has_condition


def _suggestion(text, owner, ref="t1"):
    return {
        "text": text,
        "owner": owner,
        "due_raw": None,
        "due_date": None,
        "condition": None,
        "refs": [ref],
    }


def test_scoped_disagreements_are_visible_and_not_merged():
    first = _suggestion("提交报告", "许宁")
    other = _suggestion("撰写公告", "林悦", "t2")
    last = _suggestion("分发问卷", "陆云", "t3")
    local = {"actions": [first, other]}
    cloud = {"actions": [{**first, "owner": "林悦", "due_date": "2026-12-31"}, last]}
    pairs = compare_actions(local, cloud)
    assert [r["fields"] for r in pairs] == [["owner", "due"], ["model_only"], ["local_only"]]
    assert pairs[0]["local"] == first and pairs[1]["local"] is None
    assert first["owner"] == "许宁" and first["due_date"] is None


def test_two_distinct_tasks_on_same_turn_and_reversed_order():
    a = _suggestion("修订报价单", "尹丽")
    b = _suggestion("开发样机", "王江")
    assert compare_actions({"actions": [a, b]}, {"actions": [b, a]}) == []
    assert compare_actions({"actions": [a]}, {"actions": [{**a, "refs": ["t2"]}]})[0]["fields"] == [
        "model_only"
    ]


def test_routing_unknown_owner_is_not_a_business_gate_and_dates_preserve_spacing():
    sources = {
        "t1": {
            "text": "出货检查必须在 10 月 14 日前完成，负责人今天还没有确定。",
            "speaker": "陈鹏",
        },
        "t2": {"text": "检查负责人等会后排班再指定，当前记录里保留未定。", "speaker": "陈鹏"},
    }
    fields = {
        "text": "检查出货",
        "refs": ["t1", "t2"],
        "owner": "陈鹏",
        "due_raw": "10月14日",
        "condition": "负责人等会后排班再指定",
    }
    packet = {
        "summary": [{"text": "需要检查", "refs": ["t1"]}],
        "actions": [fields],
        "decisions": [],
        "risks": [],
        "questions": [],
        "changes": [],
        "proposals": [],
    }
    action = _minutes(
        packet, {"meeting_date": "2026-10-09", "meeting_timezone": "Asia/Shanghai"}, sources
    )["actions"][0]
    assert action["owner"] is None and action["condition"] is None
    assert action["due_raw"] == "10 月 14 日" and action["due_date"] == "2026-10-14"
    assert not has_condition(sources["t2"]["text"])
    assert has_condition("负责人等会后排班再指定，只有完成验收才能交付。")
    assert has_condition("等设备送达后再安排检查。")


def test_calendar_correction_is_an_overlay_and_updates_lists(client):
    root = "/v1/studio"
    pid = client.post("/v1/product/projects", json={"name": "产品"}).json()["project_id"]
    raw = {
        "project_id": pid,
        "title": "未校正",
        "parts": [{"content": "林悦：我负责更新报告，明天交付。"}],
    }
    h = client.post(root + "/imports/preview", json=raw).json()["preview_hash"]
    mid = client.post(
        root + "/imports", json={**raw, "preview_hash": h, "idempotency_key": "one"}
    ).json()["meeting_id"]
    url = root + "/meetings/" + mid
    start = client.get(url).json()
    assert start["minutes"]["actions"][0]["due_date"] is None
    meta = {
        "title": "改正后的标题",
        "meeting_date": "2026-12-31",
        "meeting_timezone": "Asia/Shanghai",
    }
    edit = {
        "kind": "context",
        "target": "meeting",
        "value": json.dumps(meta),
        "base_revision": 0,
        "source_revision": start["source_revision"],
        "idempotency_key": "change",
    }
    assert (
        client.post(
            url + "/corrections",
            json={**edit, "value": json.dumps({**meta, "meeting_timezone": "bad"})},
        ).status_code
        == 422
    )
    assert client.post(url + "/corrections", json=edit).json() == {"revision": 1}
    doc = client.get(url).json()
    assert doc["source_revision"] == start["source_revision"]
    assert doc["minutes"]["actions"][0]["due_date"] == "2027-01-01"
    assert doc["content_revision"] == 1 and doc["imported"]["title"] == raw["title"]
    assert client.get(root + "/library").json()["meetings"][0]["title"] == meta["title"]
    assert (
        client.post(root + "/search", json={"query": "改正后"}).json()["meetings"][0]["meeting_id"]
        == mid
    )
    assert (
        client.post(root + "/brief", json={"project_id": pid}).json()["meetings"][0]["meeting_date"]
        == meta["meeting_date"]
    )
    assert client.get("/v1/meetings/" + mid).json()["meeting_date"] is None
    assert (
        client.post(
            url + "/ask",
            json={"question": "谁", "base_revision": 0, "source_revision": doc["source_revision"]},
        ).status_code
        == 409
    )
