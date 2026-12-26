"""Exercise preview, import, local Q&A, chapters, persistence and the export path.

Only the named public development fixtures are used. A fresh temporary database
is closed and reopened during the run. Internal time samples are descriptive.
"""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from scripts.public_eval.collect import HOME
from scripts.public_eval.intake import raw_inputs
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import records

API = "/v1/studio"
FIXTURES = HOME / "runs" / "journey"
HEADERS = {"X-API-Key": "local-evaluation-a"}


def fixtures(*, raw_vector=False):
    for corpus in ("academic", "bank"):
        row = max(raw_inputs(corpus, "dev"), key=lambda r: len(r[1]))
        yield corpus, "json", row[0], len(row[1]), row[3]
    for corpus in ("vcsum", "debian"):
        if corpus == "vcsum" and raw_vector:
            row = max(raw_inputs(corpus, "dev"), key=lambda r: len(r[1]))
            yield corpus, "json", row[0], len(row[1]), row[3]
            continue
        stream = records(corpus, "dev")
        if corpus == "debian":
            stream = (r for r in stream if len(r.owners) >= 1 and len(r.labels["actions"]) <= 20)
        r = max(stream, key=lambda r: sum(len(t[1]) for t in r.turns))
        data = r.payload()["parts"][0]
        yield (
            corpus,
            data["format"],
            data["content"],
            len("\n".join(text for _, text in r.turns)),
            0,
        )


def make_fixtures():
    FIXTURES.mkdir(parents=True, mode=0o700, exist_ok=True)
    for corpus, fmt, raw, _, _ in fixtures(raw_vector=True):
        filename = FIXTURES / (
            corpus + ("-raw" if corpus == "vcsum" else "") + (".txt" if fmt == "text" else ".json")
        )
        if filename.exists() and filename.read_text() == raw:
            continue
        with filename.open("x", encoding="utf-8") as f:
            f.write(raw)
        filename.chmod(0o600)


def client(path):
    cfg = Settings(
        _env_file=None,
        provider="fake",
        data_dir=path,
        api_tokens={"a": HEADERS["X-API-Key"], "b": "local-evaluation-b"},
    )
    return TestClient(create_app(cfg, FakeModel(), offline=True), headers=HEADERS)


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 2)


def response(reply):
    if reply.status_code != 200:
        raise ValueError(f"unexpected status {reply.status_code}")
    return reply.json()


def visit(c, case):
    corpus, fmt, raw, size, blank = case
    packet = {"title": corpus, "parts": [{"format": fmt, "content": raw}]}
    start = time.perf_counter()
    a = c.post(API + "/imports/preview", json=packet)
    if a.status_code != 200:
        return {"status": a.status_code, "bytes": len(raw.encode("utf-8"))}, None
    preview = a.json()
    assert preview["char_count"] == size
    assert preview["parts"][0].get("skipped_blank", 0) == blank
    post = {
        **packet,
        "preview_hash": preview["preview_hash"],
        "idempotency_key": "import-" + corpus,
    }
    saved = response(c.post(API + "/imports", json=post))
    assert saved["created"]
    assert not response(c.post(API + "/imports", json=post))["created"]
    url = API + "/meetings/" + saved["meeting_id"]
    doc = response(c.get(url))
    duration = elapsed(start)
    assert c.get(url, headers={"X-API-Key": "local-evaluation-b"}).status_code == 404
    assert not doc["recent_jobs"] and not doc["ai_minutes"]
    source = {t["id"]: t["text"] for t in doc["turns"]}
    for item in doc["minutes"]["summary"]:
        assert item["text"].removesuffix("…") in source[item["refs"][0]]
    for chapter in doc.get("chapters", []):
        assert chapter["excerpt"].removesuffix("…") in source[chapter["ref"]]
    if corpus == "academic":
        assert "specific_query_list" not in json.dumps(doc)
    version = {"source_revision": doc["source_revision"], "base_revision": doc["revision"]}
    question = "本次会议有哪些决定？"
    times = []
    for q in [question, "有哪些风险？", "本次会议有哪些决定？", "还有哪些待确认问题？", "会议摘要"]:
        start = time.perf_counter()
        answer = response(c.post(url + "/ask", json={**version, "question": q}))
        times.append(elapsed(start))
        for item in answer["items"]:
            assert all(ref in source for ref in item["refs"])
    scoped = None
    if doc.get("chapters"):
        chapter = doc["chapters"][-1]
        start = time.perf_counter()
        reply = response(
            c.post(
                url + "/ask",
                json={**version, "chapter_start": chapter["first"], "question": "会议摘要"},
            )
        )
        scoped = elapsed(start)
        assert reply["scanned_turns"] == chapter["turn_count"]
        assert all(
            int(chapter["first"][1:]) <= int(ref[1:]) <= int(chapter["last"][1:])
            for item in reply["items"]
            for ref in item["refs"]
        )
    saved_text = response(c.post(url + "/export", json={**version, "format": "json"}))["content"]
    assert [t["text"] for t in json.loads(saved_text)["turns"]] == list(source.values())
    return {
        "status": 200,
        "source_chars": size,
        "bytes": len(raw.encode("utf-8")),
        "skipped_empty": blank,
        "turns": len(source),
        "chapters": len(doc.get("chapters", [])),
        "ingest_replay_open_ms": duration,
        "question_times_ms": times,
        "median_ms": statistics.median(times),
        "scoped_ms": scoped,
        "cross_workspace_status": 404,
        "json_turns_roundtrip": True,
    }, (url, version, len(source))


def run():
    results = {}
    reopen = []
    with tempfile.TemporaryDirectory(prefix="public-meeting-check-") as directory:
        with client(Path(directory)) as c:
            assert not response(c.get(API + "/library"))["gateway"]["available"]
            for case in fixtures(raw_vector=True):
                key = case[0]
                row, check = visit(c, case)
                results[key] = row
                print(key, row, flush=True)
                if check:
                    reopen.append((key, *check))
            assert not response(c.get("/v1/product/tasks"))
        with client(Path(directory)) as c:
            for key, url, v, n in reopen:
                d = response(c.get(url))
                assert (
                    d["revision"] == v["base_revision"]
                    and d["source_revision"] == v["source_revision"]
                    and len(d["turns"]) == n
                )
                results[key]["restart_verified"] = True
    return {"code": fingerprint(), "split": "dev", "cases": results}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prepare-browser", action="store_true")
    p.add_argument("--run", required=True)
    args = p.parse_args()
    if not args.run.isalnum():
        p.error("choose a short run name")
    if args.prepare_browser:
        make_fixtures()
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    result = run()
    with (out / "journey.json").open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
