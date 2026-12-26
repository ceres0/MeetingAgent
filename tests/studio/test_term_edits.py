"""Only explicitly selected occurrences are corrected. Source, scope and history survive."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from meeting_agent.studio.term_edits import Finder, TermQuery

ROOT = "/v1/studio"
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def begin(client, body="🧭新城和新城见面。\n小文：我们准备新城方案。", second=None):
    parts = [{"content": body, "format": "text"}]
    if second:
        parts.append({"content": second, "format": "text"})
    packet = {"parts": parts, "title": "校正演练"}
    preview = client.post(ROOT + "/imports/preview", json=packet).json()
    result = client.post(
        ROOT + "/imports",
        json={**packet, "preview_hash": preview["preview_hash"], "idempotency_key": "load"},
    ).json()
    route = ROOT + "/meetings/" + result["meeting_id"]
    return route, client.get(route).json()


def version(doc):
    return {"base_revision": doc["revision"], "source_revision": doc["source_revision"]}


def preview(client, path, doc, skip=0, **kwargs):
    query = {"source": "新城", "replacement": "星程", **kwargs}
    p = client.post(path + "/terms/preview", json={**version(doc), "query": query, "skip": skip})
    assert p.status_code == 200, p.text
    return query, p.json()


def edit(doc, kind="terms", target="meeting", value="", key="picked"):
    return {
        **version(doc),
        "kind": kind,
        "target": target,
        "value": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
        "idempotency_key": key,
    }


def select(doc, query, data, indexes, key="picked"):
    return edit(
        doc,
        value={
            "query": query,
            "preview_hash": data["preview_hash"],
            "selected": [{k: data["places"][i][k] for k in ("ref", "start")} for i in indexes],
        },
        key=key,
    )


def test_repeated_text_one_revision_keeps_unselected_words_original_and_other_file(client):
    path, d = begin(client, second="小陈：新城在南边。")
    query, data = preview(client, path, d, part=0)
    assert data["total"] == 3
    assert data["places"][:2] == [
        {"ref": "t1", "start": 1, "end": 3},
        {"ref": "t1", "start": 4, "end": 6},
    ]
    payload = select(d, query, data, [2, 1])
    url = path + "/corrections"
    for _ in range(2):
        assert client.post(url, json=payload).json() == {"revision": 1}
    after = client.get(path).json()
    assert after["source_revision"] == d["source_revision"] and after["content_revision"] == 1
    assert [t["text"] for t in after["turns"]] == [
        "🧭新城和星程见面。",
        "我们准备星程方案。",
        "新城在南边。",
    ]
    assert [t["quote"] for t in after["turns"]] == [t["quote"] for t in d["turns"]]
    assert "updates" not in after["changes"][0]["value"] and after["changes"][0]["undoable"]
    assert (
        "星程"
        in client.post(path + "/ask", json={**version(after), "question": "星程方案是什么？"}).text
    )
    exported = client.post(path + "/export", json={**version(after), "format": "text"}).json()[
        "content"
    ]
    assert exported.count("星程") == 2
    search = client.post(ROOT + "/search", json={"query": "星程"}).json()
    assert search["meetings"][0]["hits"][0]["edited"]
    assert client.post(url, json=select(d, query, data, [0], key="late")).status_code == 409
    assert client.post(url, json=select(d, query, data, [0])).status_code == 409
    undo = edit(after, "undo_terms", "1", "", key="undo")
    assert client.post(url, json=undo).json() == {"revision": 2}
    restored = client.get(path).json()
    assert restored["turns"] == d["turns"] and not restored["changes"][0]["undoable"]
    assert (
        client.post(url, json=edit(restored, "undo_terms", "1", key="second-undo")).status_code
        == 409
    )


def test_prior_manual_correction_and_unrelated_bookmark_are_preserved(client):
    path, d = begin(client)
    url = path + "/corrections"
    manual = "手工写明新城的材料。"
    assert client.post(url, json=edit(d, "text", "t1", manual, key="manual")).status_code == 200
    edited = client.get(path).json()
    query, data = preview(client, path, edited)
    assert client.post(url, json=select(edited, query, data, [0, 1])).status_code == 200
    saved = client.get(path).json()
    assert client.post(url, json=edit(saved, "bookmark", "t1", "1", key="bm")).status_code == 200
    more = client.get(path).json()
    assert more["content_revision"] == 2 and more["revision"] == 3
    assert client.post(url, json=edit(more, "undo_terms", "2", key="undo")).status_code == 200
    new = client.get(path).json()
    assert new["turns"][0]["text"] == manual and new["turns"][0]["bookmark"]
    assert new["turns"][1] == d["turns"][1]


def test_later_edit_of_one_passage_blocks_the_whole_old_undo_even_if_identical(client):
    path, d = begin(client)
    q, p = preview(client, path, d)
    assert client.post(path + "/corrections", json=select(d, q, p, [0, 2])).status_code == 200
    done = client.get(path).json()
    text = done["turns"][1]["text"]
    assert (
        client.post(
            path + "/corrections", json=edit(done, "text", "t2", text, key="manual")
        ).status_code
        == 200
    )
    again = client.get(path).json()
    assert not again["changes"][0]["undoable"]
    assert (
        client.post(
            path + "/corrections", json=edit(again, "undo_terms", "1", key="undo")
        ).status_code
        == 409
    )
    assert client.get(path).json()["turns"] == done["turns"]


def test_no_wildcards_and_only_literal_english_words_and_whole_numbers():
    def places(x, w, **flags):
        return [
            x[i:j]
            for i, j, k in Finder(TermQuery(source=w, replacement="ok", **flags)).positions(x)
            if not k
        ]

    words = "Cat cat aCat cAt1 cat_name 中文cat猫 cats cat's cat’s CAT"
    assert places(words, "cat") == ["cat", "cat"]
    assert places(words, "cat", case_sensitive=False) == ["Cat", "cat", "cat", "CAT"]
    assert places("10 110 10.25 2.10 10,000 10% 10个", "10") == ["10", "10", "10"]
    assert places("版本 C++ 检查 C++", "C++") == ["C++", "C++"]
    assert not places("星程", ".*")
    assert len(places("🪁新城新城", "新城")) == 2


def test_protected_links_caps_readonly_preview_and_stale_query(client):
    path, d = begin(client, "Hub the HUB https://example.test/Hub name@hub.test Hub。")
    q, p = preview(client, path, d, source="Hub", replacement="Node", case_sensitive=False)
    assert p["total"] == 3 and p["skipped_links"] == 2
    data = select(d, q, p, [0])
    assert (
        client.post(
            path + "/terms/preview", headers=OTHER, json={**version(d), "query": q}
        ).status_code
        == 404
    )
    assert client.post(path + "/corrections", json=data, headers=OTHER).status_code == 404
    for selected in [
        [],
        [{"ref": "t1", "start": 0}] * 2,
        [{"ref": "t1", "start": 0}, {"ref": "t1", "start": 1}],
        [{"ref": "t1", "start": d["turns"][0]["text"].index("/Hub") + 1}],
        [{"ref": "t2", "start": 0}],
        [{"ref": "t1", "start": False}],
    ]:
        payload = {**json.loads(data["value"]), "selected": selected}
        assert client.post(path + "/corrections", json=edit(d, value=payload)).status_code == 422
    stale = select(d, {**q, "replacement": "Changed"}, p, [0])
    assert client.post(path + "/corrections", json=stale).status_code == 409
    assert client.get(path).json()["revision"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"source": ""},
        {"replacement": ""},
        {"source": "新城\n公司"},
        {"replacement": "新城"},
        {"replacement": "\t星程"},
        {"source": " "},
        {"part": -1},
        {"part": 3},
        {"case_sensitive": 0},
        {"source": "a" * 81},
        {"source": "ab\u0000d"},
        {"source": "a", "unexpected": False},
    ],
)
def test_invalid_preview_is_not_a_destructive_edit(client, change):
    path, d = begin(client)
    query = {"source": "新城", "replacement": "星程", **change}
    assert (
        client.post(path + "/terms/preview", json={**version(d), "query": query}).status_code == 422
    )
    assert client.get(path).json()["revision"] == 0


def test_paginated_review_preserves_exact_offsets_and_caps_selected_occurrences(client):
    path, d = begin(client, "新城" * 90 + "。")
    q, p = preview(client, path, d)
    assert p["total"] == 90 and len(p["places"]) == p["page_size"] == 24
    spots = []
    for start in range(0, 90, 24):
        _, other = preview(client, path, d, start)
        assert other["preview_hash"] == p["preview_hash"]
        spots.extend(other["places"])
    assert [v["start"] for v in spots] == list(range(0, 180, 2))
    p["places"] = spots
    assert client.post(path + "/corrections", json=select(d, q, p, range(51))).status_code == 422
    assert client.post(path + "/corrections", json=select(d, q, p, range(50))).status_code == 200
    assert client.get(path).json()["turns"][0]["text"] == "星程" * 50 + "新城" * 40 + "。"


def test_combined_growth_is_rejected_atomically(client):
    path, d = begin(client)
    initial = "新城" * 3 + "甲" * 1982
    url = path + "/corrections"
    assert client.post(url, json=edit(d, "text", "t1", initial, key="manual")).status_code == 200
    doc = client.get(path).json()
    q, p = preview(client, path, doc, replacement="星程" * 6)
    assert p["total"] == 4
    assert client.post(url, json=select(doc, q, p, [0, 1, 3])).status_code == 409
    assert client.get(path).json()["turns"] == doc["turns"]


def test_writes_racing_from_same_preview_have_one_winner(client):
    path, d = begin(client)
    q, p = preview(client, path, d)
    gate = Barrier(2)

    def save(i):
        gate.wait(timeout=5)
        return client.post(
            path + "/corrections", json=select(d, q, p, [i], key=f"request-{i}")
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, [0, 1])) == [200, 409]
    assert client.get(path).json()["turns"][0]["text"].count("星程") == 1


def test_approved_actions_keep_the_original_title_and_evidence(client):
    path, d = begin(client, "方明：我负责整理新城方案。")
    plan = {**version(d), "items": [{"owner": "方明", "title": "整理新城方案", "refs": ["t1"]}]}
    review = client.post(path + "/tasks/preview", json=plan).json()
    assert (
        client.post(
            path + "/tasks",
            json={**plan, "decision": "approve", "preview_hash": review["preview_hash"]},
        ).status_code
        == 200
    )
    tasks = client.get("/v1/product/tasks").json()
    q, p = preview(client, path, d)
    assert client.post(path + "/corrections", json=select(d, q, p, [0])).status_code == 200
    after = client.get(path).json()
    assert "星程" in after["minutes"]["actions"][0]["text"]
    assert tasks[0]["title"] == "整理新城方案" and client.get("/v1/product/tasks").json() == tasks


def test_optional_context_controls_preview_and_commit_rematches_each_position(client):
    path, d = begin(client, body="新城会议。\n新城电池测试。\n新城紧急呼叫。")
    q, p = preview(client, path, d, context="电池")
    assert p["places"] == [{"ref": "t2", "start": 0, "end": 2}]
    payload = select(d, q, p, [0])
    info = json.loads(payload["value"])
    info["selected"].append({"ref": "t1", "start": 0})
    assert client.post(path + "/corrections", json=edit(d, value=info)).status_code == 422
    assert client.post(path + "/corrections", json=payload).status_code == 200
    assert [t["text"] for t in client.get(path).json()["turns"]] == [
        "新城会议。",
        "星程电池测试。",
        "新城紧急呼叫。",
    ]
    insensitive = TermQuery(source="word", replacement="term", context="ZERO", case_sensitive=False)
    finder = Finder(insensitive)
    assert list(finder.positions("one zero word")) == [(9, 13, None)]
    assert not list(finder.positions("one word"))
