"""Evaluate evidence returned for a known public registration number; no status updates."""

import argparse
import json
import math
import re
import statistics
import time
from collections import Counter

from meeting_agent.storage import Store
from meeting_agent.studio.continuity import Search, search
from meeting_agent.studio.inquiry import Inquiry, investigate
from scripts.public_eval.inquiry_archive import CHANGE, WORK
from scripts.public_eval.sources import digest


def token(row, code):
    """Strip all names and content before saving the reading exercise."""
    text = row["text"].strip()
    raw = re.sub(r"^<trackbot>\s+", "", text, flags=re.I)
    record = CHANGE.fullmatch(raw)
    if record and record[2] == code and (row.get("speaker") or "trackbot").casefold() == "trackbot":
        return "closed" if record[1].lower() == "closed" else "reopened"
    if row.get("kind") == "origin" or re.match(r"^Created ACTION-\d+\b", raw, re.I):
        return "opened"
    if re.search(r" -- due \d{4}-\d\d-\d\d -- (OPEN|PENDING|CLOSED)", raw, re.I):
        return "summary"
    return "mention"


def run(store, g, group, arm):
    pid = g["pid"]
    scores = Counter()
    cards = {}
    latency = []
    for number, tid, day, history in g["tasks"]:
        topic = "ACTION-" + number
        key = digest(group + ":" + number)
        start = time.perf_counter()
        if arm == "search":
            response = search(store, "local", Search(project_id=pid, query=topic, mode="exact"))
            hits = [
                {**h, "meeting_date": m["meeting_date"]}
                for m in response["meetings"]
                for h in m["hits"]
            ]
            scores["more"] += int(response["has_more"])
        else:
            params = {"task_id": tid} if arm == "id" else {"subject": topic}
            response = investigate(store, "local", Inquiry(project_id=pid, **params))
            hits = response["evidence"] + [
                h for item in response["findings"] for h in item["evidence"]
            ]
            scores.update(
                steps=response["coverage"]["steps"],
                task=int(any(item["task_id"] == tid for item in response["findings"])),
                unsafe=sum(item["verdict"] == "reported" for item in response["findings"]),
                wrong_task=sum(item["task_id"] != tid for item in response["findings"]),
            )
        latency.append(1000 * (time.perf_counter() - start))
        facts = [[hit["meeting_date"], token(hit, number)] for hit in hits]
        events = [v for v in facts if v[0] and v[0] > day and v[1] in {"closed", "reopened"}]
        eligible = bool(history)
        valid = eligible and history[-1] in events
        scores.update(
            total=1,
            with_event=int(eligible),
            found=int(valid),
            no_notice=int(not eligible),
            negative_clear=int(not eligible and not events),
            unsupported=int(any(x not in history for x in events)),
            cards=len(facts),
            multi=int(len(facts) > 3),
            empty=int(not facts),
        )
        cards[key] = {"rows": facts, "start": day, "latest": history[-1] if history else None}
    return {
        "summary": {
            "counts": dict(scores),
            "sample": digest("|".join(sorted(cards))),
            "p50_ms": round(statistics.median(latency), 2),
            "p95_ms": round(sorted(latency)[math.ceil(0.95 * len(latency)) - 1], 2),
        },
        "cases": cards,
    }


def main(arms):
    source = json.loads((WORK / "tasks.json").read_text())
    s = Store(WORK / "notices/business.db")
    try:
        for arm in arms:
            for group, project in source.items():
                target = WORK / f"reader-{group}-{arm}.json"
                result = run(s, project, group, arm)
                print(arm, group, result["summary"], flush=True)
                if target.exists() and json.loads(target.read_text())["cases"] != result["cases"]:
                    raise ValueError("existing sample changed")
                if not target.exists():
                    target.write_text(json.dumps(result))
    finally:
        s.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("arms", nargs="+", choices=("search", "prior", "id", "number"))
    main(p.parse_args().arms)
