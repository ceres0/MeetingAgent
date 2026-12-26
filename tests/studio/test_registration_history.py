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
