"""A reviewed set of unlabelled turns is an atomic overlay, never an identity claim."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

IMPORT = "/v1/studio/imports"


def make(client):
    packet = {
        "parts": [
            {
                "format": "json",
                "content": json.dumps(
                    {
                        "turns": [
                            {"text": "我来整理测试报告。"},
                            {"text": "我来安排回访。"},
                            {"text": "发言人已确认。", "speaker": "原姓名"},
                            {"text": "我来登记反馈。"},
                        ]
                    },
                    ensure_ascii=False,
                ),
            },
            {"format": "text", "content": "另一份文件的发言。"},
        ]
    }
    plan = client.post(IMPORT + "/preview", json=packet).json()
    result = client.post(
        IMPORT, json={**packet, "preview_hash": plan["preview_hash"], "idempotency_key": "load"}
    ).json()
    url = "/v1/studio/meetings/" + result["meeting_id"]
    return url, client.get(url).json()


def edit(d, kind="speakers", target="t1", value=None, *, key="group"):
    if value is None:
        value = {"name": "邵冉", "refs": ["t4", "t1"]}
    return {
        "base_revision": d["revision"],
        "source_revision": d["source_revision"],
        "idempotency_key": key,
        "kind": kind,
        "target": target,
        "value": json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value,
    }


def test_one_group_one_revision_replay_stale_draft_and_undo(client):
    route, d = make(client)
    data = edit(d)
    url = route + "/corrections"
    for _ in range(2):
        assert client.post(url, json=data).json() == {"revision": 1}
    v1 = client.get(route).json()
    assert v1["content_revision"] == 1 and v1["revision"] == 1 and v1["changes"][0]["undoable"]
    assert v1["speakers"] == {"邵冉": 2, "原姓名": 1}
    assert [v["original_speaker"] for v in v1["turns"]] == [None, None, "原姓名", None, None]
    assert json.loads(v1["changes"][0]["value"])["refs"] == ["t1", "t4"]
    assert v1["source_revision"] == d["source_revision"]
    assert any(v["owner"] == "邵冉" and "t1" in v["refs"] for v in v1["minutes"]["actions"])
    assert not client.get("/v1/product/tasks").json()
    assert client.post(url, json=edit(d, key="other")).status_code == 409
    assert client.post(url, json=edit(v1, key="again")).status_code == 409
    assert (
        client.post(
            url, json=edit(v1, "text", "t1", "我来整理第二版测试报告。", key="correction")
        ).status_code
        == 200
    )
    v2 = client.get(route).json()
    undo = edit(v2, "undo_speakers", "1", "", key="undo")
    assert client.post(url, json=undo).json() == {"revision": 3}
    assert client.post(url, json=undo).json() == {"revision": 3}
    v3 = client.get(route).json()
    assert v3["content_revision"] == 3 and v3["speakers"] == {"原姓名": 1}
    assert v3["turns"][0]["text"] == "我来整理第二版测试报告。"
    assert v3["turns"][0]["quote"] == d["turns"][0]["quote"]
    assert not v3["changes"][0]["undoable"]
    assert (
        client.post(url, json=edit(v3, "undo_speakers", "1", "", key="undo-new")).status_code == 409
    )
    assert client.post(url, json=data).json() == {"revision": 1}
    assert client.get(route).json()["revision"] == 3


@pytest.mark.parametrize("subject", ["新发言人", "邵冉", ""])
def test_later_single_edit_always_wins_even_if_name_is_identical(client, subject):
    route, d = make(client)
    url = route + "/corrections"
    assert client.post(url, json=edit(d)).status_code == 200
    assert (
        client.post(
            url, json=edit(client.get(route).json(), "speaker", "t4", subject, key="fix")
        ).status_code
        == 200
    )
    latest = client.get(route).json()
    assert not latest["changes"][0]["undoable"]
    assert (
        client.post(url, json=edit(latest, "undo_speakers", "1", "", key="undo")).status_code == 409
    )
    assert client.get(route).json()["turns"][3]["speaker"] == (subject or None)


@pytest.mark.parametrize(
    "bad",
    [
        {"refs": ["t1"], "name": "甲"},
        {"refs": ["t1", "t1"], "name": "甲"},
        {"refs": ["t1", "t5"], "name": "甲"},
        {"refs": ["t1", "t7"], "name": "甲"},
        {"refs": ["t1", "t3"], "name": "甲"},
        {"refs": ["t2", "t4"], "name": "甲"},
        {"refs": ["t1", "t4"], "name": "甲\n乙"},
        {"refs": ["t1", "t4"], "name": ""},
        {"refs": ["t1", "t4"], "name": "甲", "actor": "unsafe"},
        {"refs": ["t1"] * 51, "name": "甲"},
    ],
)
def test_no_auto_overwrite_mixing_sources_or_partial_acceptance(client, bad):
    route, d = make(client)
    response = client.post(route + "/corrections", json=edit(d, value=bad))
    assert response.status_code in {409, 422}
    assert not client.get(route).json()["changes"]


def test_concurrent_reviewers_cannot_both_assign_shared_turns(client):
    route, d = make(client)
    gate = Barrier(2)

    def save(i):
        row = edit(
            d, key="writer" + i, value={"name": i, "refs": ["t1", "t2" if i == "甲" else "t4"]}
        )
        gate.wait(timeout=10)
        return client.post(route + "/corrections", json=row).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(save, ["甲", "乙"]))
    assert sorted(statuses) == [200, 409]
    doc = client.get(route).json()
    assert doc["revision"] == 1 and len(doc["speakers"]) == 2
    assert sum(t["edited"] for t in doc["turns"]) == 2
