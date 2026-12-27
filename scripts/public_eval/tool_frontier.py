"""Measure the benefit of routing separately from retrieval in the same SQLite snapshots."""

import argparse
import json
import math
import random
import statistics
import time
from collections import Counter, defaultdict

from meeting_agent.storage import Store
from meeting_agent.studio.inquiry import Inquiry, Investigation, investigate
from scripts.public_eval.blind_topics import CORPUS, SERIES, SPACE
from scripts.public_eval.sources import digest

GOAL = "只查这个议题第一次和最后一次出现的原话，不需要任务"
PROBES = {
    "pfcc": "f276577ef3ffd491b3c6f1c5cec97331f3c4d5148cdf52fa7c8bb1fefdfe5684",
    "ppsigs": "3bb9a106ab59ab057822e496bb11ec1a62c0af67b5a4bf22c8b7e6f6b9b4306d",
}


class Meter(Investigation):
    def result(self):
        result = super().result()
        result["decoded"] = self.room.chars
        result["routed"] = getattr(self, "routed_complete", False)
        result["index_chars"] = sum(len(v or "") for v in (self.room.index or {}).values())
        return result


class Schedule(Meter):
    order = ("recent_topic", "history")

    def run(self):
        for name in self.order[: self.request.max_steps]:
            self.execute(name)
            self.done.add(name)
            self.trace.append({"tool": name})
        if len(self.order) > self.request.max_steps:
            self.room.limits.add("steps")


class Older(Schedule):
    order = ("history", "recent_topic")


class Routed(Meter):
    """Policy-only comparison. Same two partition tools, with index observations."""

    def run(self):
        # The index is paid for and counted even when no document is opened.
        possible = {r["meeting_id"] for r in self.room.candidates((self.subject,))}
        recent = {r["meeting_id"] for r in self.room.rows[:12]}
        active = [(len(possible & recent), "recent_topic"), (len(possible - recent), "history")]
        order = [arm for count, arm in sorted(active, reverse=True) if count]
        if not order:
            # One actual tool request still accounts for computing the negative.
            order = ["recent_topic"]
        for name in order[: self.request.max_steps]:
            self.execute(name)
            self.trace.append({"tool": name})
        if len(order) > self.request.max_steps:
            self.room.limits.add("steps")
        self.routed_complete = not self.room.limits


class Combined(Meter):
    """A strong alternative: one batch over the complete project, no planning."""

    def run(self):
        self.mentions, _ = self.room.topic(self.subject, self.room.rows, discover=False)
        self.trace.append({"tool": "whole_project"})


def trial(store, setup, record, strategy, limit, focus="investigate"):
    key, subject, category, days = record
    q = Inquiry(
        project_id=setup["project"],
        subject=subject,
        goal=GOAL,
        focus=focus,
        planner="local",
        max_steps=limit,
    )
    start = time.perf_counter()
    result = investigate(store, SPACE, q, strategy=strategy)
    elapsed = (time.perf_counter() - start) * 1000
    c = result["coverage"]
    if c["steps"] > limit or not result["read_only"] or c["meetings"] != len(setup["dates"]):
        raise ValueError("incorrect tool or scope budget")
    matches = set()
    wrong = 0
    for v in result["evidence"]:
        day = v["meeting_date"]
        if setup["dates"].get(day) != v["meeting_id"]:
            raise ValueError("project leak")
        if day in days and (
            subject in v["text"].casefold()
            or v.get("kind") == "label"
            and subject in (v.get("speaker") or "").casefold()
        ):
            matches.add(day)
        else:
            wrong += 1
    trace = [s["tool"] for s in result["trace"]]
    finished = bool(
        {"history", "recent_topic"} <= set(trace)
        or "whole_project" in trace
        or c.get("timeline_complete")
        or result["routed"]
    )
    completed = bool(
        not wrong
        and (days and {days[0], days[-1]} <= matches or not days and finished and not matches)
    )
    return (
        key,
        category,
        {
            "success": int(completed),
            "wrong": int(bool(wrong)),
            "partial": int(result["state"] == "partial"),
            "steps": c["steps"],
            "opened": c["documents_read"],
            "characters": result["decoded"],
            "prefilter": c["text_prefilter"],
            "indexed": result["index_chars"],
            "shown": len(result["evidence"]),
            "labels": sum(h.get("kind") == "label" for h in result["evidence"]),
            "passes": c.get("filter_passes", len(trace)),
        },
        trace,
        elapsed,
    )


def summary(rows):
    counts = Counter()
    per = defaultdict(Counter)
    times = []
    for value in rows.values():
        flags = value["flags"]
        bucket = per[value["category"]]
        counts.update(flags)
        bucket.update(total=1, success=flags["success"], wrong=flags["wrong"])
        times.extend(value["ms"])
    return {
        "counts": dict(counts),
        "total": len(rows),
        "groups": dict(per),
        "keys": digest("|".join(sorted(rows))),
        "p50_ms": round(statistics.median(times), 3),
        "p95_ms": round(sorted(times)[math.ceil(len(times) * 0.95) - 1], 3),
    }


def measure(team, version):
    setup = json.loads((CORPUS / (team + ".json")).read_text())
    questions = setup["questions"]
    if digest(json.dumps(questions)) != PROBES[team]:
        raise ValueError("frozen query set changed")
    methods = {"recent": Schedule, "older": Older, "combined": Combined}
    if version == "before":
        methods = {"old": Meter, **methods}
    else:
        methods.update(adaptive=Routed, ends=Meter)
    results = defaultdict(dict)
    store = Store(CORPUS / "public.sqlite")
    try:
        arms = [
            (k, b)
            for k in methods
            for b in [1, 2, 3]
            if (k not in {"recent", "older", "combined"} or b != 3)
            and (k not in {"combined", "ends"} or b == 1)
        ]
        randomizer = random.Random(941)
        for iteration in range(3):
            batch = [(key, limit, q) for key, limit in arms for q in questions]
            randomizer.shuffle(batch)
            for name, limit, q in batch:
                r = trial(
                    store,
                    setup,
                    q,
                    methods[name],
                    limit,
                    "timeline" if name == "ends" else "investigate",
                )
                key, category, flags, trace, ms = r
                rows = results[f"{name}_{limit}"]
                row = rows.setdefault(
                    key, {"flags": flags, "category": category, "trace": trace, "ms": []}
                )
                if row["flags"] != flags or row["trace"] != trace:
                    raise ValueError("repeated result changed")
                row["ms"].append(round(ms, 4))
            print(version, team, "pass", iteration + 1, flush=True)
    finally:
        store.close()
    for arm, rows in sorted(results.items()):
        s = summary(rows)
        print(arm, s["counts"], s["p50_ms"], s["p95_ms"], flush=True)
        path = CORPUS / f"{version}-{team}-{arm}.json"
        if path.exists():
            raise ValueError("use a new comparison directory")
        path.write_text(json.dumps({"summary": s, "rows": rows}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("team", choices=SERIES)
    p.add_argument("version", choices=["before", "after", "timing"])
    opts = p.parse_args()
    measure(opts.team, opts.version)
