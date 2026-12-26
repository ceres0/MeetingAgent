import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from meeting_agent.studio.analysis_cache import AnalysisCache

DOC = {"meeting_id": "m", "source_revision": "rev", "content_revision": 1}


def test_cached_payload_cannot_be_mutated_or_cross_a_consent_boundary():
    cache = AnalysisCache()

    def get(scope="scope", doc=DOC, section=None):
        return cache.get(
            scope,
            doc,
            "minutes",
            lambda: {"text": [scope, doc["content_revision"], section]},
            section=section,
        )

    expected = get()
    expected["text"][0] = "mutated"
    assert get()["text"] == ["scope", 1, None]
    assert get(scope="other")["text"][0] == "other"
    assert get(doc={**DOC, "content_revision": 2})["text"][1] == 2
    assert get(section="t2")["text"][2] == "t2"
    assert (
        cache.get("scope", {**DOC, "source_revision": "changed"}, "minutes", lambda: "fresh")
        == "fresh"
    )
    assert cache.get("scope", DOC, "chapters", lambda: "chapter") == "chapter"


def test_payload_age_capacity_and_oversize_exclusion():
    times = [3]
    cache = AnalysisCache(limit=20, capacity=2, ttl=5, clock=lambda: times[0])

    def get(key, value):
        return cache.get("a", DOC, key, lambda: value)

    assert get("a", "ok") == "ok"
    assert get("b", "x" * 40) == "x" * 40
    assert get("b", "small") == "small"
    assert get("a", "cached") == "ok"
    get("c", "data")
    assert get("b", "new") == "new"
    times[0] += 5
    assert get("c", "refreshed") == "refreshed"
    get("d", "1234567890")
    assert cache._bytes <= 20
    cache.clear()
    assert cache._bytes == 0


def test_parallel_builds_share_work_and_an_edit_cannot_reinsert_a_stale_result():
    cache = AnalysisCache()
    entered = threading.Event()
    release = threading.Event()

    def build():
        entered.set()
        assert release.wait(5)
        return {"shape": "old"}

    with ThreadPoolExecutor(max_workers=4) as pool:
        first = pool.submit(cache.get, "a", DOC, "minutes", build)
        assert entered.wait(5)
        cache.invalidate("a", "m")
        current = cache.get("a", DOC, "minutes", lambda: {"shape": "current"})
        release.set()
        assert first.result() == {"shape": "old"}
        assert cache.get("a", DOC, "minutes", lambda: 1) == current
    calls = []

    def once():
        calls.append(1)
        return {"rows": [1]}

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: cache.get("b", DOC, "minutes", once), range(40)))
        assert len(calls) == 1 and len(set(id(r) for r in results)) == 40


def test_failed_work_is_not_cached():
    cache = AnalysisCache()

    def broken():
        raise ValueError("example failure")

    with pytest.raises(ValueError):
        cache.get("a", DOC, "chapters", broken)
    assert cache.get("a", DOC, "chapters", lambda: "healthy") == "healthy"


def test_transcript_edit_is_visible_to_the_next_local_question(client, monkeypatch):
    from meeting_agent.studio import api

    route = "/v1/studio"
    packet = {"parts": [{"content": "林静：最终决定采用蓝色包装。\n林静：下次再讨论交期。"}]}
    preview = client.post(route + "/imports/preview", json=packet).json()
    saved = client.post(
        route + "/imports",
        json={**packet, "preview_hash": preview["preview_hash"], "idempotency_key": "meeting"},
    ).json()
    url = route + "/meetings/" + saved["meeting_id"]
    calls = []
    original = api.local_minutes

    def instrumented(doc):
        calls.append(doc["content_revision"])
        return original(doc)

    monkeypatch.setattr(api, "local_minutes", instrumented)
    doc = client.get(url).json()
    fields = {"source_revision": doc["source_revision"], "base_revision": 0}

    def edit(kind, value, revision):
        assert (
            client.post(
                url + "/corrections",
                json={
                    **fields,
                    "base_revision": revision,
                    "kind": kind,
                    "target": "t1",
                    "value": value,
                    "idempotency_key": str(revision),
                },
            ).status_code
            == 200
        )

    def answer(revision):
        return client.post(
            url + "/ask", json={**fields, "base_revision": revision, "question": "会议决定了什么？"}
        )

    assert "蓝色" in answer(0).text
    edit("bookmark", "1", 0)
    assert answer(0).status_code == 409
    assert "蓝色" in answer(1).text and calls == [0]
    edit("text", "最终决定采用绿色包装。", 1)
    response = answer(2)
    assert "绿色" in response.text and "蓝色" not in response.text and calls == [0, 2]
