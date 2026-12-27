"""Ablate scheduling and retrieval ranking separately on the pre-existing SCS replay."""

import argparse
import json
from collections import defaultdict

from meeting_agent.storage import Store
from meeting_agent.studio.inquiry import Investigation
from scripts.public_eval.blind_topics import CORPUS
from scripts.public_eval.inquiry_archive import WORK as ARCHIVE
from scripts.public_eval.inquiry_study import Fixed, score_topics
from scripts.public_eval.tool_frontier import Meter, summary


class Ordered(Meter):
    next_link = Fixed.next_link
    run = Fixed.run


class Ranked(Meter):
    """Same high-level schedule as Ordered. Only ranking is changed."""

    run = Fixed.run
    next_link = Investigation.next_link


class Fused(Meter):
    """A batched retrieval baseline with the same candidate prefilter and ranking."""

    def run(self):
        self.mentions, self.references = self.room.topic(
            self.subject, self.room.rows, discover=True
        )
        self.trace.append({"tool": "whole_project"})
        if self.request.max_steps > 1 and self.next_link():
            self.execute("follow_link")
            self.trace.append({"tool": "follow_link"})


class Preselected(Meter):
    """Freeze the ranking before opening any of the related meetings."""

    def run(self):
        self.mentions, self.references = self.room.topic(
            self.subject, self.room.rows, discover=True
        )
        self.trace.append({"tool": "whole_project"})
        candidates = []
        for _ in range(self.request.max_steps - 1):
            target = self.next_link()
            if not target:
                break
            candidates.append(target)
            self.visited.add(target)
        self.visited.clear()
        for target in candidates:
            if target != self.next_link():
                raise ValueError("ranking changed after initial choice")
            self.execute("follow_link")
            self.trace.append({"tool": "follow_link"})


METHODS = {"ordered": Ordered, "ranked": Ranked, "batched": Fused, "agent": Meter}


def measure(split, rounds=3, release=False):
    methods = {"batched": Fused, "preselected": Preselected, "agent": Meter} if release else METHODS
    prefix = "final-hops" if release else "hops"
    store = Store(ARCHIVE / "topics.sqlite")
    table = defaultdict(dict)
    try:
        runs = [(k, n) for k in methods for n in (2, 3)]
        for r in range(rounds):
            # Interleave methods. New read snapshot per question, no answer cache.
            order = runs[r * 3 :] + runs[: r * 3]
            if r == 1:
                order.reverse()
            for name, n in order:
                target = table[f"{name}_{n}"]
                for key, c, dt, trace in score_topics(
                    store, "measurement", split, None, strategy=methods[name], limit=n
                ):
                    c["wrong"] = int(bool(c["direct_mismatch"] or c["chain_mismatch"]))
                    if len(trace) > n or c["direct_mismatch"] or c["chain_mismatch"]:
                        raise ValueError("illegal step or evidence")
                    row = target.setdefault(
                        key,
                        {
                            "flags": dict(c),
                            "category": "eligible" if c["possible"] else "other",
                            "trace": trace,
                            "ms": [],
                        },
                    )
                    if row["flags"] != dict(c) or row["trace"] != trace:
                        raise ValueError("non-reproducible result")
                    row["ms"].append(round(dt * 1000, 4))
                print(split, r, name, n, len(target), flush=True)
    finally:
        store.close()
    for arm, observations in table.items():
        info = summary(observations)
        out = CORPUS / f"{prefix}-{split}-{arm}.json"
        with out.open("x") as f:
            json.dump({"summary": info, "rows": observations}, f)
        print(
            arm,
            info["counts"]["success"],
            info["counts"]["independent"],
            info["counts"]["steps"],
            info["p95_ms"],
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=("dev", "test"))
    p.add_argument("--release", action="store_true")
    args = p.parse_args()
    measure(args.split, release=args.release)
