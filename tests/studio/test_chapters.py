import json

from meeting_agent.studio.boundary import decode, predict, vectors
from meeting_agent.studio.boundary_weights import COEFFICIENTS
from meeting_agent.studio.chapters import offsets, outline
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.chapters_study import matched

BASE = "/v1/studio"
LOG = "\n".join(
    [
        "10:11:01 <Lin> #topic Storage architecture",
        "10:11:10 <Lin> We decided to use a local mirror for archived labels.",
        "10:15:30 <Bo> #topic Field service",
        "10:15:45 <Bo> We decided to extend the warranty for tourists.",
        "10:15:55 <Lin> The invoice must be provided in each case.",
    ]
)


def packet(*parts):
    return {"title": "Chapter test", "parts": [{"content": t} for t in parts]}


def create(client, *parts):
    data = packet(*parts)
    preview = client.post(BASE + "/imports/preview", json=data).json()
    saved = client.post(
        BASE + "/imports",
        json={**data, "preview_hash": preview["preview_hash"], "idempotency_key": "new"},
    ).json()
    url = BASE + "/meetings/" + saved["meeting_id"]
    doc = client.get(url).json()
    return url, doc, {"source_revision": doc["source_revision"], "base_revision": doc["revision"]}


def test_explicit_agenda_is_cited_and_can_scope_a_local_question(client):
    url, doc, v = create(client, LOG)
    chapters = doc["chapters"]
    assert len(chapters) == 2
    assert chapters[0]["excerpt"] == "Storage architecture"
    assert chapters[0]["kind"] == "agenda"
    assert chapters[-1]["first"] == "t3"
    ask = {"question": "做了哪些决定？", **v}
    both = client.post(url + "/ask", json=ask).json()
    assert len(both["items"]) == 2
    reply = client.post(url + "/ask", json={**ask, "chapter_start": "t3"}).json()
    assert reply["scanned_turns"] == 3 and reply["total_turns"] == 5
    assert reply["chapter"] == chapters[-1]
    assert len(reply["items"]) == 1 and reply["items"][0]["refs"] == ["t4"]
    assert "archived" not in json.dumps(reply)
    for ref in ["t1", "t3"]:
        q = {**v, "question": "archived labels", "chapter_start": ref}
        result = client.post(url + "/ask", json=q).json()
        assert result["insufficient"] == (ref == "t3")
    bad = client.post(url + "/ask", json={**ask, "chapter_start": "t4"})
    assert bad.status_code == 409 and bad.json()["code"] == "stale_chapter"
    assert client.post(url + "/ask", json={**ask, "chapter_start": "../"}).status_code == 422
    assert not client.get(BASE + "/library").json()["gateway"]["available"]
    assert not client.get("/v1/product/tasks").json()


def test_markdown_includes_navigation_only_on_request_and_respects_privacy(client):
    url, _, v = create(
        client, LOG.replace("Field service", "Field team test@example.test <script>")
    )
    out = {**v, "format": "markdown", "redact_contacts": True}
    a = client.post(url + "/export", json=out).json()["content"]
    assert "分段导航" not in a
    b = client.post(
        url + "/export", json={**out, "include_chapters": True, "include_evidence": True}
    ).json()["content"]
    assert "分段导航" in b and "t3–t5" in b
    assert "test@example.test" not in b and "<script>" not in b and "邮箱" in b


def test_a_correction_invalidates_section_questions(client):
    url, doc, v = create(client, LOG)
    ok = client.post(
        url + "/corrections",
        json={
            **v,
            "kind": "text",
            "target": "t3",
            "value": "Next discussion.",
            "idempotency_key": "edit",
        },
    )
    assert ok.status_code == 200
    res = client.post(
        url + "/ask",
        json={**v, "chapter_start": doc["chapters"][-1]["first"], "question": "Field service?"},
    )
    assert res.status_code == 409 and res.json()["code"] == "stale_document"
    assert not client.get(url).json()["chapters"]


def test_files_and_original_ids_are_preserved_and_no_raw_titles_are_stored():
    discussion = "\n".join(
        [
            f"{'甲' if i % 3 == 0 else '乙'}：{'谢谢，接下来请谈谈新议题。' if i % 10 == 0 else ''}"
            + "主要讨论跨区复核和问题跟踪机制。" * 10
            for i in range(100)
        ]
    )
    m, p = normalize(Intake.model_validate(packet(discussion, LOG)))
    turns = document(m.model_dump(mode="json"), p, [])["turns"]
    a = outline(turns)
    assert a == outline(turns)
    seen = []
    by = {t["id"]: t for t in turns}
    for c in a:
        inside = turns[int(c["first"][1:]) - 1 : int(c["last"][1:])]
        assert c["turn_count"] == len(inside)
        assert {t["part"] for t in inside} == {c["part"]}
        assert by[c["ref"]] in inside and c["excerpt"].removesuffix("…") in by[c["ref"]]["text"]
        seen += inside
    assert seen == turns


def test_one_to_one_boundaries_and_bounded_cost_on_many_short_turns():
    assert matched([5, 6, 7], [6], 1) == 1
    assert matched([2, 4], [1, 3], 1) == 2
    turns = [{"id": f"t{i}", "speaker": "A", "text": "嗯", "part": 0} for i in range(1, 4002)]
    pos = offsets(turns)
    feats = vectors(turns, pos)
    assert len(feats) <= 480
    ranks = predict(feats, COEFFICIENTS)
    seq = decode(pos, ranks, offset=1.5, strength=0.5)
    assert sorted(set(seq)) == seq and len(seq) <= 31
    assert not outline(turns[:5])


def test_native_topics_survive_round_trip_but_never_enter_evidence(client):
    rows = [
        {"text": "本周有两批订单进入仓库。", "topic": "内部编号 ZX312", "speaker": "李敏"},
        {"text": "第二批有少量损耗。", "topic": "内部编号 ZX312", "speaker": "赵强"},
        {"text": "讨论配送时段。", "topic": "外送策略", "speaker": "赵强"},
        {"text": "最后一次发车是十点整。", "speaker": "李敏"},
    ]
    data = {
        "title": "Only metadata",
        "parts": [{"format": "json", "content": json.dumps({"turns": rows}, ensure_ascii=False)}],
    }
    plan = client.post(BASE + "/imports/preview", json=data).json()
    saved = client.post(
        BASE + "/imports",
        json={**data, "preview_hash": plan["preview_hash"], "idempotency_key": "topics"},
    ).json()
    url = BASE + "/meetings/" + saved["meeting_id"]
    d = client.get(url).json()
    opts = {"source_revision": d["source_revision"], "base_revision": 0}
    assert [(c["first"], c["last"], c["title"]) for c in d["chapters"]] == [
        ("t1", "t2", "内部编号 ZX312"),
        ("t3", "t4", "外送策略"),
    ]
    assert all("ZX312" not in t["quote"] and "ZX312" not in t["text"] for t in d["turns"])
    q = client.post(url + "/ask", json={**opts, "question": "ZX312"}).json()
    assert q["insufficient"] and not q["items"]
    out = client.post(url + "/export", json={**opts, "format": "json"}).json()["content"]
    assert json.loads(out)["turns"][2]["topic"] == "外送策略"
    m, p = normalize(Intake(parts=[{"format": "json", "content": out}]))
    assert outline(document(m.model_dump(mode="json"), p, [])["turns"]) == d["chapters"]
    assert (
        "ZX312"
        not in client.post(url + "/export", json={**opts, "format": "markdown"}).json()["content"]
    )
    assert (
        "ZX312"
        in client.post(
            url + "/export", json={**opts, "format": "markdown", "include_chapters": True}
        ).json()["content"]
    )
