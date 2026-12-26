"""Reproducible warm-session latency and answer-consistency study on four long fixtures."""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from scripts.public_eval.collect import HOME
from scripts.public_eval.journey import API, client, fixtures, response
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import digest


def measure(c, case):
    name, fmt, raw, _, _ = case
    packet = {"title": name, "parts": [{"format": fmt, "content": raw}]}
    preview = response(c.post(API + "/imports/preview", json=packet))
    saved = response(
        c.post(
            API + "/imports",
            json={**packet, "preview_hash": preview["preview_hash"], "idempotency_key": name},
        )
    )
    url = API + "/meetings/" + saved["meeting_id"]
    doc = response(c.get(url))
    ch = doc["chapters"][-1]
    v = {"base_revision": doc["revision"], "source_revision": doc["source_revision"]}
    items = [
        ("full", "会议摘要", None),
        ("full", "有待确认的问题吗？", None),
        (
            "topic",
            "committee budget"
            if name == "bank"
            else "training data"
            if name == "academic"
            else "会议讨论的话题"
            if name == "vcsum"
            else "conference schedule",
            None,
        ),
        ("section", "会议摘要", ch["first"]),
        ("section", "有哪些风险？", ch["first"]),
    ]
    timing = {}
    samples = []
    for _ in range(5):
        for group, q, first in items:
            start = time.perf_counter()
            reply = response(
                c.post(url + "/ask", json={**v, "chapter_start": first, "question": q})
            )
            dt = 1000 * (time.perf_counter() - start)
            timing.setdefault(group, []).append(dt)
            samples.append(reply)
    assert samples[:5] * 5 == samples
    return {
        "chars": case[3],
        "answer_digest": digest(json.dumps(samples[:5], sort_keys=True, ensure_ascii=False)),
        "latency": {
            k: {
                "n": len(times),
                "p50_ms": round(statistics.median(times), 3),
                "p95_ms": round(sorted(times)[int(0.95 * (len(times) - 1))], 3),
            }
            for k, times in timing.items()
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    args = p.parse_args()
    if not args.run.isalnum():
        p.error("use alphanumeric run names")
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    rows = {}
    with (
        tempfile.TemporaryDirectory(prefix="public-meeting-latency-") as root,
        client(Path(root)) as c,
    ):
        for case in fixtures():
            rows[case[0]] = measure(c, case)
            print(case[0], rows[case[0]]["latency"], flush=True)
    with (out / "latency.json").open("x") as f:
        json.dump({"code": fingerprint(), "data": rows}, f, indent=2)
