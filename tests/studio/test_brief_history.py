"""A project agenda can expand its evidence without expanding the user's manual scope."""

from datetime import date, timedelta

import pytest

from meeting_agent.studio.issues import issue_key
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake

BASE = "/v1/studio"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def project(client, name):
    return client.post("/v1/product/projects", json={"name": name}).json()["project_id"]


def add(client, key, content, *, day=None, team):
    store = client.app.state.store
    doc = Intake(
        title=f"评审 {key}",
        meeting_date=day,
        project_id=team,
        parts=[{"format": "text", "content": content}],
    )
    plan = ingest(store, "a", doc)
    return ingest(
        store,
        "a",
        ImportRequest(
            **doc.model_dump(), preview_hash=plan["preview_hash"], idempotency_key=str(key)
        ),
    )["meeting_id"]


def find(client, query, project_id):
    return client.post(
        BASE + "/search", json={"query": query, "project_id": project_id, "mode": "exact"}
    ).json()


def request(client, pid, topics, **params):
    response = client.post(BASE + "/brief", json={"project_id": pid, "topics": topics, **params})
    assert response.status_code == 200, response.text
    return response.json()


def import_history(client, amount=15):
    pid = project(client, "门店例行讨论")
    ids = []
    for n in range(amount):
        text = "第" + str(n + 1) + "次跟进 https://github.com/Example-Team/pick-up/issues/76"
        if n == 0:
            text += "\n## 会议纪要\n**议题1、门店取件试点**\n会议结论：原则上同意。\n需要先完成无障碍验收。\n遗留问题：补齐轮椅通道验收表。"
        ids.append(add(client, n, text, day=date(2025, 1, 1) + timedelta(days=n), team=pid))
    return pid, ids


def test_history_preserves_explicit_qualifications_and_only_supplements_the_configured_scope(
    client,
):
    pid, ids = import_history(client)
    q = ["门店取件试点"]
    current = request(client, pid, q)
    assert current["scope"]["core"] == 12 and not current["scope"]["supplement"]
    assert ids[0] not in [m["meeting_id"] for m in current["meetings"]]
    result = request(client, pid, q, include_history=True)
    assert result["scope"]["historical"] == ids[:1] and result["scope"]["scanned"] == 15
    evidence = result["topics"][0]["evidence"]
    assert [e["kind"] for e in evidence] == ["heading", "outcome", "condition", "pending"]
    assert all(e.get("historical") and e["meeting_id"] == ids[0] for e in evidence)
    assert any(p.get("ref") == evidence[-1]["ref"] for p in result["prompts"])
    selected = request(client, pid, q, meeting_ids=ids[-1:], include_history=True)
    assert selected["scope"] == {
        "core": 1,
        "supplement": False,
        "historical": [],
        "explicit": True,
        "scanned": 1,
    }
    assert "轮椅通道" not in str(selected)
    none = request(client, pid, [], include_history=True)
    assert len(none["meetings"]) == 12 and not none["scope"]["supplement"]


def test_complete_ticket_timelines_and_an_explicit_drilldown_retain_project_isolation(client):
    pid, ids = import_history(client)
    ticket = "example-team/pick-up#76"
    other = add(client, "outside", ticket, team=project(client, "同名工单"))
    r = request(client, pid, [ticket], include_history=True)
    t = r["topics"][0]
    records = t["evidence"]
    assert len(records) == 12 and t["more_records"] == 3
    assert [(v["meeting_id"], v["when"]) for v in records[:2]] == [
        (ids[-1], "latest"),
        (ids[0], "earliest"),
    ]
    assert all(v["kind"] == "reference" for v in records)
    query = find(client, ticket, project_id=pid)
    assert query["reference"] and query["matched"] == 15
    assert {v["meeting_id"] for v in query["meetings"]} == set(ids)
    assert other not in str(r) and other not in str(query)
    assert not request(client, pid, ["example-team/pick-up#7"], include_history=True)["topics"][0][
        "evidence"
    ]
    assert not find(client, "example-team/wrong#76", project_id=pid)["meetings"]
    assert (
        client.post(
            BASE + "/brief", json={"project_id": pid, "topics": [ticket]}, headers=OTHER
        ).status_code
        == 404
    )
    assert (
        client.post(
            BASE + "/brief",
            json={"project_id": pid, "meeting_ids": [other], "include_history": True},
        ).status_code
        == 404
    )
    assert (
        client.patch(BASE + "/meetings/" + ids[0] + "/flags", json={"archived": True}).status_code
        == 200
    )
    revised = request(client, pid, [ticket], include_history=True)
    assert revised["topics"][0]["evidence"][1]["meeting_id"] == ids[1] and ids[0] not in str(
        revised
    )


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("https://github.com/Owner/team/issues/438#issuecomment-99", "owner/team#438"),
        ("https://github.com/Owner/team/pull/438/files", "owner/team#438"),
        ("地址：https://github.com/owner/team/issues/438.", "owner/team#438"),
        ("URL:https://github.com/owner/team/issues/438", "owner/team#438"),
        ("[Owner/TEAM#438]", "owner/team#438"),
        ("owner/team#438", "https://github.com/owner/team/pull/438?plain=1"),
    ],
)
def test_explicit_github_reference_accepts_source_forms_without_fetching(text, target):
    issue = issue_key(target)
    assert issue and issue.pattern().search(text)


@pytest.mark.parametrize(
    "source",
    [
        "unrelated/owner/team#438",
        "notowner/team#438",
        "owner/team#4388",
        "owner/team#438a",
        "owner/team-2#438",
        "https://not-github.com/owner/team/issues/438",
        "https://github.com.example.test/owner/team/issues/438",
        "https://github.com/owner/not-team/pull/438",
    ],
)
def test_no_inferred_link_for_a_different_owner_repository_or_number(source):
    assert not issue_key("owner/team#438").pattern().search(source)


def test_no_job_or_network_needed_and_suspicious_input_is_not_a_github_identifier():
    assert issue_key("https://fake.example.test/org/repo/pull/1") is None
    assert issue_key("file://github.com/org/repo/issues/2") is None
    assert issue_key("org/repo#123 plus a second issue") is None


def test_whole_url_is_preferred_and_short_only_is_distinguished(client):
    pid = project(client, "界面")
    add(
        client,
        "latest",
        "team/pickup#42\nhttps://github.com/team/pickup/issues/42",
        team=pid,
        day="2024-12-14",
    )
    add(client, "earlier", "team/pickup#42", team=pid, day="2024-11-14")
    add(client, "undated", "team/pickup#42 已遗留", team=pid)
    items = request(client, pid, ["team/pickup#42"])["topics"][0]["evidence"]
    assert [v["kind"] for v in items] == ["reference", "reference_short", "reference_short"]
    assert "https://" in items[0]["text"] and items[0]["when"] == "latest"
    assert items[1]["when"] == "earliest" and "when" not in items[2]


def test_field_value_survives_colon_parsing_but_never_an_explicit_text_edit(client):
    pid = project(client, "版本")
    mid = add(
        client,
        "field",
        "## 会议纪要\n**议题1、回看位置**\n会议结论：\n候选字段API名：item_key。\n遗留问题：无。",
        team=pid,
        day="2023-12-01",
    )
    r = request(client, pid, ["回看位置"])
    values = r["topics"][0]["evidence"]
    assert [v["kind"] for v in values] == ["heading", "outcome", "none_pending"]
    assert values[0]["text"] == "回看位置"
    assert values[1]["text"] == "候选字段API名：item_key。"
    assert not r["prompts"]
    route = BASE + "/meetings/" + mid
    d = client.get(route).json()
    e = {
        "base_revision": 0,
        "source_revision": d["source_revision"],
        "kind": "text",
        "target": values[1]["ref"],
        "value": "仅保留索引。",
        "idempotency_key": "update",
    }
    assert client.post(route + "/corrections", json=e).status_code == 200
    changed = request(client, pid, ["回看位置"])
    assert "item_key" not in str(changed)
    assert changed["topics"][0]["evidence"][1]["text"] == "仅保留索引。"


def test_each_of_six_topics_keeps_earliest_and_latest_within_shared_budget(client):
    pid = project(client, "共同名额")
    keys = [f"demo/project#{i + 11}" for i in range(6)]
    start = date(2024, 3, 1)
    per = {k: [] for k in keys}
    for i in range(36):
        text = keys[i % 6] if i < 24 else "无关联的其他记录。"
        mid = add(client, i, text, team=pid, day=start + timedelta(days=i))
        if text in per:
            per[text].append(mid)
    result = request(client, pid, keys, include_history=True)
    assert len(result["meetings"]) == 24
    assert len(result["scope"]["historical"]) == 12
    for v in result["topics"]:
        target = per[v["title"]]
        assert [item["meeting_id"] for item in v["evidence"]] == [target[-1], target[0]]
        assert v["more_records"] == 2 and v["history_matches"] == 4


def test_expansion_cannot_spill_unrelated_older_tasks_or_change_current_decisions(client):
    pid, ids = import_history(client)
    mid = ids[0]
    d = client.get(BASE + "/meetings/" + mid).json()
    item = {"owner": "现场主管", "title": "补齐轮椅通道验收表", "refs": [d["turns"][-1]["id"]]}
    plan = {"base_revision": 0, "source_revision": d["source_revision"], "items": [item]}
    path = BASE + "/meetings/" + mid + "/tasks"
    h = client.post(path + "/preview", json=plan).json()["preview_hash"]
    assert (
        client.post(path, json={**plan, "decision": "approve", "preview_hash": h}).status_code
        == 200
    )
    result = request(client, pid, ["门店取件试点"], include_history=True)
    assert result["scope"]["historical"] == [mid]
    assert not result["tasks"] and not result["decisions"]
    explicit = request(client, pid, ["门店取件试点"], meeting_ids=[mid])
    assert len(explicit["tasks"]) == 1 and explicit["tasks"][0]["meeting_id"] == mid
