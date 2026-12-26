"""Search has to find real, current, in-scope evidence before applying a result limit."""

import json
from datetime import date, timedelta

import pytest

from meeting_agent.studio.archive_search import PAGE, _bounds, window
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake

BASE = "/v1/studio"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def project(client, value):
    return client.post("/v1/product/projects", json={"name": value}).json()["project_id"]


def add(client, key, content, *, day=None, team=None, title=None):
    source = (
        {"format": "text", "content": content}
        if isinstance(content, str)
        else {"format": "json", "content": json.dumps(content, ensure_ascii=False)}
    )
    packet = Intake(title=title or f"例会{key}", meeting_date=day, project_id=team, parts=[source])
    store = client.app.state.store
    plan = ingest(store, "a", packet)
    request = ImportRequest(
        **packet.model_dump(), preview_hash=plan["preview_hash"], idempotency_key=str(key)
    )
    return ingest(store, "a", request)["meeting_id"]


def find(client, text, *, mode="exact", **args):
    result = client.post(BASE + "/search", json={"query": text, "mode": mode, **args})
    assert result.status_code == 200
    return result.json()


def test_complete_agenda_wins_over_more_recent_mentions_and_page_has_a_stable_end(client):
    topic = "续借设备"
    day = date(2021, 1, 1)
    title = add(client, "name", "开场。", title=topic, day=day)
    heading = add(
        client,
        "agenda",
        "会议纪要\n**议题1、续借设备**\n会议结论：同意试行。",
        day=day + timedelta(days=1),
    )
    ids = [
        add(client, n, "周明：本周没有续借设备的登记。", day=day + timedelta(days=n + 2))
        for n in range(85)
    ]
    a = find(client, topic)
    b = find(client, topic, offset=PAGE)
    c = find(client, topic, offset=PAGE * 2)
    assert a["matched"] == a["checked"] == a["total"] == 87
    assert a["meetings"][0]["hits"] == [] and a["meetings"][0]["kind"] == "title"
    assert a["meetings"][1]["kind"] == "topic"
    assert [v["meeting_id"] for d in (a, b, c) for v in d["meetings"]] == [
        title,
        heading,
        *reversed(ids),
    ]
    assert a["has_more"] and b["has_more"] and not c["has_more"]
    assert not find(client, topic, offset=500)["meetings"]
    assert find(client, topic, mode="related")["checked"] == PAGE


def test_date_project_workspace_and_archive_filters_apply_to_actual_content(client):
    a, b = project(client, "甲组"), project(client, "乙组")
    x = add(client, "x", "甲组核对设备明细。", team=a, day="2025-04-07")
    add(client, "y", "待核对设备明细。", team=a)
    add(client, "z", "乙组核对设备明细。", team=b, day="2025-04-07")
    only = {"project_id": a, "after": "2025-04-07", "before": "2025-04-07"}
    result = find(client, "设备明细", **only)
    assert result["total"] == result["matched"] == 1
    assert result["meetings"][0]["meeting_id"] == x
    other = client.post(
        BASE + "/search", json={"query": "设备明细", "project_id": a}, headers=OTHER
    )
    assert other.status_code == 404
    assert not client.post(BASE + "/search", json={"query": "设备明细"}, headers=OTHER).json()[
        "meetings"
    ]
    assert (
        client.post(
            BASE + "/search", json={"query": "设备", "after": "2025-02-01", "before": "2025-01-01"}
        ).status_code
        == 422
    )
    assert (
        client.patch(BASE + "/meetings/" + x + "/flags", json={"archived": True}).status_code == 200
    )
    assert find(client, "设备", **only)["total"] == 0
    assert find(client, "设备", project_id=a)["matched"] == 1
    assert find(client, "设备")["matched"] == 2


def test_query_in_metadata_and_text_corrections_never_use_retired_words_or_memo(client):
    mid = add(client, "spoken", {"turns": [{"speaker": 'Amélie "F"', "text": "这次先看前端。"}]})
    path = BASE + "/meetings/" + mid
    expected = find(client, '"F"')["meetings"]
    assert expected[0]["hits"][0]["by_speaker"]

    def edit(kind, target, value):
        d = client.get(path).json()
        result = client.post(
            path + "/corrections",
            json={
                "source_revision": d["source_revision"],
                "base_revision": d["revision"],
                "kind": kind,
                "target": target,
                "value": value,
                "idempotency_key": kind,
            },
        )
        assert result.status_code == 200

    edit("alias", 'Amélie "F"', "联络人")
    edit("text", "t1", "需要明晚处理的维护窗口。")
    edit("memo", "meeting", "仅供自己阅读的便签。")
    for removed in ["前端", "便签", "Amélie"]:
        assert find(client, removed)["matched"] == 0
    assert find(client, "联络人")["matched"] == 1
    assert find(client, "维护窗口")["meetings"][0]["hits"][0]["edited"]


@pytest.mark.parametrize(
    ("s", "word", "expected"),
    [
        ("closed ACTION-1200 and ACTION-12.", "action-12", "ACTION-12"),
        ("see ACTION-123", "action-12", None),
        ("次序为 17.01%", "7.01%", None),
        ("#1213", "#121", None),
        ("release v2.43", "v2.4", None),
        ("no 10.4.3", "10.4", None),
        ("word_21x word_21", "word_21", "word_21"),
        ("🔋Straße und Handbuch", "strasse", "Straße"),
        ("ßs", "s", "s"),
        ("🧭İstanbul", "i", None),
        ("验收[4.*]未完", "[4.*]", "[4.*]"),
    ],
)
def test_literal_offsets_and_identifier_boundaries(s, word, expected):
    position = _bounds(s, word)
    if expected is None:
        assert position is None
        return
    left, right = position
    assert s[left:right] == expected
    snippet, visit = window(s, position)
    assert snippet[visit["start"] : visit["end"]] == expected


def test_late_highlight_maps_to_the_original_text_and_numeric_prefix_is_not_a_match(client):
    raw = "电" * 350 + "🧭Straße + 工单 ACTION-3210，复核在周三。"
    add(client, "case", raw)
    found = find(client, "strasse")["meetings"][0]["hits"][0]
    assert len(found["text"]) <= 320 and found["text"].startswith("…")
    a, b = found["highlight"], found["position"]
    assert found["text"][a["start"] : a["end"]] == raw[b["start"] : b["end"]] == "Straße"
    assert not find(client, "ACTION-321")["meetings"]
    assert find(client, "ACTION-3210")["matched"] == 1


def test_auto_keeps_related_search_available_without_labeling_loose_matches_as_exact(client):
    add(client, "a", "周和：上周的验收报告已经回复，我们正在修改测试样例。")
    query = "验收报告 测试样例"
    exact = find(client, query)
    assert not exact["meetings"] and exact["checked"] == 1
    auto = client.post(BASE + "/search", json={"query": query}).json()
    assert auto["mode"] == "related" and auto["meetings"]
    assert all(not v["exact"] for v in auto["meetings"])
    assert find(client, "测试样例", mode="auto")["mode"] == "exact"


def test_original_and_grouped_names_use_only_current_aliases_across_undo(client):
    mid = add(client, "group", {"turns": [{"text": "重新核对。"}, {"text": "下次评审。"}]})
    path = BASE + "/meetings/" + mid
    d = client.get(path).json()

    def save(revision, kind, target, value):
        payload = {
            "kind": kind,
            "target": target,
            "value": value,
            "idempotency_key": kind,
            "base_revision": revision,
            "source_revision": d["source_revision"],
        }
        assert client.post(path + "/corrections", json=payload).status_code == 200

    raw = json.dumps({"name": '邵"甲"', "refs": ["t1", "t2"]}, ensure_ascii=False)
    save(0, "speakers", "t1", raw)
    assert find(client, '邵"甲"')["matched"] == 1
    save(1, "undo_speakers", "1", "")
    assert not find(client, '邵"甲"')["meetings"]


def test_grouped_spelling_correction_remains_searchable_at_the_join_and_after_undo(client):
    mid = add(client, "joins", "重新核对明天的安排。")
    path = BASE + "/meetings/" + mid
    d = client.get(path).json()
    v = {"source_revision": d["source_revision"], "base_revision": 0}
    q = {"source": "明天", "replacement": '下周"甲"组'}
    h = client.post(path + "/terms/preview", json={**v, "query": q}).json()
    selection = {
        "query": q,
        "preview_hash": h["preview_hash"],
        "selected": [{"ref": "t1", "start": 4}],
    }
    assert (
        client.post(
            path + "/corrections",
            json={
                **v,
                "kind": "terms",
                "target": "meeting",
                "idempotency_key": "a",
                "value": json.dumps(selection),
            },
        ).status_code
        == 200
    )
    result = find(client, '下周"甲"组的安排')
    assert result["matched"] == 1 and result["meetings"][0]["hits"][0]["content_revision"] == 1
    assert not find(client, "明天")["meetings"]
    assert (
        client.post(
            path + "/corrections",
            json={
                **v,
                "base_revision": 1,
                "kind": "undo_terms",
                "target": "1",
                "idempotency_key": "b",
                "value": "",
            },
        ).status_code
        == 200
    )
    assert find(client, "核对明天")["matched"] == 1 and not find(client, '下周"甲"')["meetings"]
