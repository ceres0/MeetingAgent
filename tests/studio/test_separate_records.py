"""The review can distinguish two real assignments without weakening idempotency."""

from concurrent.futures import ThreadPoolExecutor

import pytest

ROOT = "/v1/studio"
TASKS = "/v1/product/tasks"
TITLE = "review the draft accessibility checklist"


def row(nick, person, n):
    return f"Action: {nick} to {TITLE}\ntrackbot: Created ACTION-{n} - {TITLE} [on {person} - due 2026-05-09]."


def imported(c, text=None):
    packet = {
        "parts": [
            {
                "content": text
                or row("megan", "Megan Blue", 14) + "\n" + row("terry", "Terry Snow", 15)
            }
        ]
    }
    p = c.post(ROOT + "/imports/preview", json=packet).json()
    r = c.post(
        ROOT + "/imports",
        json={**packet, "preview_hash": p["preview_hash"], "idempotency_key": "input"},
    )
    url = ROOT + "/meetings/" + r.json()["meeting_id"]
    doc = c.get(url).json()
    return url + "/tasks", {
        "source_revision": doc["source_revision"],
        "base_revision": 0,
        "items": [
            {"title": a["text"], "refs": a["refs"], "owner": a.get("owner") or "megan"}
            for a in doc["minutes"]["actions"]
        ],
    }


def preview(c, url, req):
    p = c.post(url + "/preview", json=req)
    assert p.status_code == 200
    p = p.json()
    return p, {**req, "decision": "approve", "preview_hash": p["preview_hash"]}


def test_human_token_covers_both_identifiers_and_reordered_replays_share_source_links(client):
    url, req = imported(client)
    p, body = preview(client, url, req)
    separate = p["separate"]
    assert {s["record"] for s in separate["groups"][0]["records"]} == {"ACTION-14", "ACTION-15"}
    for version in [body, {**body, "separate_records": "f" * 64}]:
        assert client.post(url, json=version).status_code == 409
    assert client.get(TASKS).json() == []
    correct = {**body, "separate_records": separate["token"]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: client.post(url, json=correct).json(), range(2)))
    assert sorted(r["replayed"] for r in replies) == [False, True]
    assert replies[0]["task_ids"] == replies[1]["task_ids"]
    tasks = client.get(TASKS).json()
    assert len(tasks) == 2 and {t["owner"] for t in tasks} == {"megan", "terry"}
    assert all(t["title"] == TITLE for t in tasks)
    assert {t.get("identity_origin") for t in tasks} == {
        "meeting_source_anchor",
        "human_declared_distinct",
    }
    second, reverse = preview(client, url, {**req, "items": req["items"][::-1]})
    assert not second.get("separate")
    replay = client.post(url, json=reverse)
    assert replay.status_code == 200 and replay.json()["created"] == 0
    assert len(client.get(TASKS).json()) == 2


def test_review_expires_when_one_task_is_created_after_preview(client):
    url, req = imported(client)
    first = {**req, "items": req["items"][:1]}
    second = {**req, "items": req["items"][1:]}
    _, old = preview(client, url, second)
    _, chosen = preview(client, url, first)
    assert client.post(url, json=chosen).status_code == 200
    assert client.post(url, json=old).status_code == 409
    p, body = preview(client, url, second)
    assert p["separate"]["groups"][0]["existing"] == 1
    assert (
        client.post(url, json={**body, "separate_records": p["separate"]["token"]}).json()[
            "created"
        ]
        == 1
    )
    assert len(client.get(TASKS).json()) == 2


@pytest.mark.parametrize("change", ["missing", "same_person", "same_id", "owner", "changed_title"])
def test_cannot_approve_a_forced_exception_without_matching_source_fields(client, change):
    a = row("megan", "Megan Blue", 14)
    b = row(
        "terry",
        "Megan Blue" if change == "same_person" else "Terry Snow",
        14 if change == "same_id" else 15,
    )
    if change == "missing":
        b = b.splitlines()[0]
    url, req = imported(client, a + "\n" + b)
    if change == "owner":
        req["items"][0]["owner"] = "someone else"
    if change == "changed_title":
        for x in req["items"]:
            x["title"] = "A different task"
    p, body = preview(client, url, req)
    assert not p.get("separate")
    assert client.post(url, json={**body, "separate_records": "0" * 64}).status_code == 409
    assert client.post(url, json=body).status_code == 409
    assert client.get(TASKS).json() == []
