"""Later receipts are a reason to review an existing task, never proof of completion."""

from concurrent.futures import ThreadPoolExecutor

import pytest

ROOT = "/v1/studio"
PROJECTS = "/v1/product/projects"
TASKS = "/v1/product/tasks"
TITLE = "draft the support guide"
NOTICE = "trackbot: action-72: Mei Park to Draft the support guide -- due 2026-01-13 -- OPEN"
CLOSED = "trackbot: Closed action-72."
REOPEN = "trackbot: Re-opened action-72."
SOURCE = f"Action: mei: {TITLE}\ntrackbot: Created ACTION-72 - Draft the support guide [on Mei Park - due 2026-01-13]."


def add(client, pid, body, day="2026-01-15", label="followup"):
    parts = body if isinstance(body, list) else [body]
    data = {
        "title": label,
        "project_id": pid,
        "meeting_date": day,
        "parts": [{"content": t} for t in parts],
    }
    preview = client.post(ROOT + "/imports/preview", json=data).json()
    result = client.post(
        ROOT + "/imports",
        json={**data, "preview_hash": preview["preview_hash"], "idempotency_key": label},
    ).json()
    return ROOT + "/meetings/" + result["meeting_id"]


def approve(client, pid, conditional=False, key="original"):
    url = add(client, pid, SOURCE, "2026-01-06", key)
    doc = client.get(url).json()
    data = {
        "base_revision": 0,
        "source_revision": doc["source_revision"],
        "items": [{"title": TITLE, "owner": "mei", "refs": ["t1"], "conditional": conditional}],
    }
    p = client.post(url + "/tasks/preview", json=data).json()
    result = client.post(
        url + "/tasks", json={**data, "preview_hash": p["preview_hash"], "decision": "approve"}
    )
    return url, result.json()["task_ids"][0]


@pytest.fixture
def pid(client):
    return client.post(PROJECTS, json={"name": "Design"}).json()["project_id"]


def resolve(doc, choice="completed"):
    first = doc["followups"][0]
    return {
        "base_revision": doc["revision"],
        "source_revision": doc["source_revision"],
        "task_id": first["task_id"],
        "task_version": first["task_version"],
        "resolution": choice,
        "decision": "confirm",
        "preview_hash": first["resolutions"][choice],
    }


@pytest.mark.parametrize("choice", ["completed", "cancelled"])
def test_explicit_manual_result_is_bound_to_its_own_preview_and_replayed_once(client, pid, choice):
    origin, tid = approve(client, pid)
    url = add(client, pid, NOTICE + "\n" + CLOSED)
    doc = client.get(url).json()
    lead = doc["followups"][0]
    assert not lead["suggested"] and "preview_hash" not in lead
    assert lead["refs"] == ["t1", "t2"] and lead["registration"]["source_ref"] == "t1"
    assert lead["registration"]["id"] == "ACTION-72" and lead["issue"] == "record_verify"
    args = resolve(doc, choice)
    patch = url + "/followups"
    wrong = "completed" if choice == "cancelled" else "cancelled"
    for alternative in [None, wrong]:
        assert client.post(patch, json={**args, "resolution": alternative}).status_code == 409
    assert (
        client.post(patch, json=args, headers={"X-API-Key": "test-workspace-beta-key"}).status_code
        == 404
    )
    assert client.get(TASKS).json()[0]["status"] == "open"
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: client.post(patch, json=args).json(), range(2)))
    assert sorted(q.get("replayed") for q in result) == [False, True]
    assert client.post(patch, json={**args, "resolution": wrong}).status_code == 409
    tasks = client.get(TASKS).json()
    assert len(tasks) == 1 and tasks[0]["status"] == choice and tasks[0]["version"] == 2
    detail = client.get(ROOT + "/tasks/" + tid).json()
    assert len(detail["history"]) == 1
    latest = detail["history"][0]["followup"]
    assert latest["registration"]["origin"].startswith("Action: mei")
    assert latest["prompt"]["text"].startswith("action-72") and latest["refs"] == ["t1", "t2"]
    assert detail["approved"]["title"] == TITLE
    assert not client.get(url).json()["followups"]
    reopened = add(client, pid, REOPEN, "2026-01-18", "later")
    hint = client.get(reopened).json()["followups"][0]
    assert hint["issue"] == "record_reopened" and not hint.get("resolutions")


@pytest.mark.parametrize(
    ("text", "issue"),
    [
        (CLOSED, "record_id_only"),
        ([NOTICE, CLOSED], "record_id_only"),
        (NOTICE.replace("Park", "Day") + "\n" + CLOSED, "record_difference"),
        (NOTICE.replace("13", "14") + "\n" + CLOSED, "record_difference"),
        (NOTICE.replace("support", "sales") + "\n" + CLOSED, "record_difference"),
        (NOTICE + "\n" + CLOSED + "\n" + REOPEN, "ambiguous"),
        (NOTICE + "\n" + CLOSED + "\n" + CLOSED, "ambiguous"),
        (NOTICE + "\n" + "Tom: Discuss.\n" * 15 + CLOSED, "record_id_only"),
    ],
)
def test_unverified_filing_cannot_supply_a_progress_decision(client, pid, text, issue):
    approve(client, pid)
    url = add(client, pid, text)
    lead = client.get(url).json()["followups"][0]
    assert lead["issue"] == issue and lead["suggested"] is None and "resolutions" not in lead


@pytest.mark.parametrize(
    "reason",
    [
        "source_edit",
        "prior_archived",
        "same_day",
        "unscheduled",
        "blocked",
        "other_project",
        "newer",
        "task_changed",
        "two_ids",
        "different_bot",
    ],
)
def test_never_offers_unverified_or_stale_updates(client, pid, reason):
    origin, tid = approve(client, pid, reason == "blocked")
    target = pid
    if reason == "other_project":
        target = client.post(PROJECTS, json={"name": "Other"}).json()["project_id"]
    if reason == "two_ids":
        approve(client, pid, key="duplicate record")
    url = add(
        client,
        target,
        NOTICE
        + "\n"
        + (CLOSED.replace("trackbot", "Rae") if reason == "different_bot" else CLOSED),
        None if reason == "unscheduled" else "2026-01-06" if reason == "same_day" else "2026-01-15",
    )
    earlier = client.get(url).json()
    if reason == "source_edit":
        original = client.get(origin).json()
        assert (
            client.post(
                origin + "/corrections",
                json={
                    "kind": "text",
                    "target": "t1",
                    "value": "different action",
                    "base_revision": 0,
                    "idempotency_key": "edit",
                    "source_revision": original["source_revision"],
                },
            ).status_code
            == 200
        )
    if reason == "prior_archived":
        assert client.patch(origin + "/flags", json={"archived": True}).status_code == 200
    if reason == "newer":
        add(client, pid, REOPEN, "2026-01-18", "new status")
    if reason == "task_changed":
        assert (
            client.patch(
                TASKS + "/" + tid,
                json={
                    "base_version": 1,
                    "reason": "reassigned",
                    "idempotency_key": "owner",
                    "patch": {"owner": "New person"},
                },
            ).status_code
            == 200
        )
    assert all(
        not row.get("resolutions") and not row.get("suggested")
        for row in client.get(url).json()["followups"]
    )
    if reason in {"other_project", "prior_archived", "different_bot"}:
        assert not client.get(url).json()["followups"]
    if reason in {"newer", "source_edit", "prior_archived", "task_changed"}:
        assert client.post(url + "/followups", json=resolve(earlier)).status_code == 409


def fill_earlier(client, pid):
    for n in range(12):
        add(client, pid, f"Review {n}", day=f"2026-02-{n + 1:02d}", label=f"later-{n}")


def older(client, pid, **kwargs):
    response = client.post(ROOT + "/task-review", json={"project_id": pid, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


def test_review_trace_is_read_only_scope_bound_and_invalidated_on_correction(client, pid):
    origin, tid = approve(client, pid)
    target = add(client, pid, NOTICE + "\n" + CLOSED)
    fill_earlier(client, pid)
    brief = client.post(ROOT + "/brief", json={"project_id": pid}).json()
    assert brief["tasks"] == [] and brief["earlier_open"] == 1
    manual = client.post(
        ROOT + "/brief",
        json={"project_id": pid, "meeting_ids": [brief["meetings"][0]["meeting_id"]]},
    ).json()
    assert "earlier_open" not in manual and not manual["tasks"]
    board = older(client, pid)
    assert board["counts"] == {"all": 1, "observed": 1, "unmatched": 0, "blocked": 0}
    task = board["tasks"][0]
    assert task["task_id"] == tid and task["status"] == "open"
    event = task["evidence"]
    assert event["number"] == "ACTION-72" and event["kind"] == "closed"
    assert target.endswith(event["meeting_id"]) and event["ref"] == "t2"
    assert not {"resolutions", "preview_hash", "suggested"} & (set(event) | set(task))
    assert not older(client, pid, category="unmatched")["tasks"]
    assert (
        client.post(
            ROOT + "/task-review",
            json={"project_id": pid},
            headers={"X-API-Key": "test-workspace-beta-key"},
        ).status_code
        == 404
    )
    foreign = client.post(PROJECTS, json={"name": "Other"}).json()["project_id"]
    assert not older(client, foreign, snapshot=board["snapshot"])["tasks"]
    doc = client.get(target).json()
    patch = {
        "source_revision": doc["source_revision"],
        "base_revision": doc["revision"],
        "kind": "text",
        "target": "t2",
        "value": "Still open.",
        "idempotency_key": "other",
    }
    assert client.post(target + "/corrections", json=patch).status_code == 200
    changed = older(client, pid, offset=20, snapshot=board["snapshot"])
    assert changed["restarted"] and changed["offset"] == 0 and changed["counts"]["unmatched"] == 1
    assert changed["tasks"][0]["evidence"] is None
    assert client.get(TASKS).json()[0]["version"] == 1
    assert client.patch(origin + "/flags", json={"archived": True}).status_code == 200
    assert not older(client, pid)["tasks"]


@pytest.mark.parametrize("state", ["completed", "cancelled"])
def test_manual_progress_removes_an_older_item_and_never_reuses_its_snapshot(client, pid, state):
    _, tid = approve(client, pid)
    event = add(client, pid, NOTICE + "\n" + CLOSED)
    fill_earlier(client, pid)
    old = older(client, pid)
    assert (
        client.post(event + "/followups", json=resolve(client.get(event).json(), state)).status_code
        == 200
    )
    changed = older(client, pid, snapshot=old["snapshot"])
    assert changed["restarted"] and not changed["tasks"]
    assert not client.post(ROOT + "/brief", json={"project_id": pid}).json()["earlier_open"]
    assert client.get(ROOT + "/tasks/" + tid).json()["status"] == state


def test_concurrent_archive_cannot_repopulate_a_newer_review_cache(client, pid, monkeypatch):
    from threading import Event

    from meeting_agent.studio import backlog

    approve(client, pid)
    status = add(client, pid, NOTICE + "\n" + CLOSED)
    fill_earlier(client, pid)
    at_snapshot = Event()
    resume = Event()
    actual = backlog._observations

    def delayed(*args):
        if not at_snapshot.is_set():
            at_snapshot.set()
            assert resume.wait(15)
        return actual(*args)

    monkeypatch.setattr(backlog, "_observations", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(older, client, pid)
        assert at_snapshot.wait(10)
        try:
            assert client.patch(status + "/flags", json={"archived": True}).status_code == 200
            now = older(client, pid)
            assert now["tasks"][0]["evidence"] is None
        finally:
            resume.set()
        prior = first.result(timeout=10)
    assert prior["tasks"][0]["evidence"]["kind"] == "closed"
    assert now["snapshot"] != prior["snapshot"]
    assert older(client, pid) == now


def test_registered_task_is_not_matched_from_an_unrelated_claim_or_same_day(client, pid):
    approve(client, pid, conditional=True)
    fill_earlier(client, pid)
    add(client, pid, CLOSED, day="2026-01-06", label="same")
    add(client, pid, "Asha: Closed action-72.", day="2026-01-07", label="person")
    add(client, pid, CLOSED, day=None, label="undated")
    a = older(client, pid, category="blocked")
    assert a["counts"] == {"all": 1, "blocked": 1, "observed": 0, "unmatched": 1}
    add(client, pid, CLOSED, day="2026-01-21", label="close")
    b = older(client, pid, category="observed", snapshot=a["snapshot"])
    assert b["restarted"] and b["tasks"][0]["evidence"]["kind"] == "closed"
    add(client, pid, REOPEN, day="2026-01-23", label="reopen")
    assert older(client, pid)["tasks"][0]["evidence"]["kind"] == "reopened"
    assert client.get(TASKS).json()[0]["version"] == 1


def test_older_plain_work_is_paginated_and_renamed_tasks_recheck_their_evidence(client, pid):
    titles = [f"整理第{n:02d}批登记清单" for n in range(24)]
    url = add(
        client,
        pid,
        "\n".join(f"小方：我负责{title}。" for title in titles),
        day="2026-01-05",
        label="plan",
    )
    doc = client.get(url).json()
    payload = {
        "source_revision": doc["source_revision"],
        "base_revision": doc["revision"],
        "items": [
            {"title": title, "owner": "小方", "refs": ["t" + str(i + 1)]}
            for i, title in enumerate(titles)
        ],
    }
    preview = client.post(url + "/tasks/preview", json=payload)
    assert preview.status_code == 200
    approval = client.post(
        url + "/tasks",
        json={**payload, "decision": "approve", "preview_hash": preview.json()["preview_hash"]},
    )
    assert approval.status_code == 200
    keys = approval.json()["task_ids"]
    late = add(client, pid, "小方：整理第07批登记清单已经完成。", day="2026-01-29")
    fill_earlier(client, pid)
    a = older(client, pid)
    b = older(client, pid, offset=20, snapshot=a["snapshot"])
    assert a["has_more"] and not b["has_more"] and not b["restarted"]
    assert len(a["tasks"]) == 20 and len(b["tasks"]) == 4
    assert {t["task_id"] for t in a["tasks"] + b["tasks"]} == set(keys)
    marked = older(client, pid, category="observed")["tasks"]
    assert len(marked) == 1 and marked[0]["task_id"] == keys[7]
    ev = marked[0]["evidence"]
    assert ev["kind"] == "mention" and late.endswith(ev["meeting_id"])
    assert not any(k in ev for k in ("suggested", "resolutions", "preview_hash"))
    result = client.patch(
        TASKS + "/" + keys[7],
        json={
            "base_version": 1,
            "patch": {"title": "核实排期"},
            "reason": "调整作业内容",
            "idempotency_key": "edited",
        },
    )
    assert result.status_code == 200
    new = older(client, pid, offset=20, snapshot=b["snapshot"])
    assert new["restarted"] and new["offset"] == 0
    assert new["counts"]["unmatched"] == 24 and not new["counts"]["observed"]
