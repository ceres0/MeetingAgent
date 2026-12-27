"""Paired first/last one-read probe. Synthetic requests, original public meeting locations."""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio.inquiry import Inquiry, investigate
from scripts.public_eval.inquiry_archive import WORK
from scripts.public_eval.inquiry_goals import CHECK, PROMPTS, TRANSFER
from scripts.public_eval.inquiry_study import names
from scripts.public_eval.sources import digest


class MostRecent:
    def choose(self, goal, signals, options):
        return "locate_last"


def run(store, data, split, arm, planner, transfer=False, check=False):
    timings = []
    counts = Counter()
    details = []
    start_at = 64 if check else 32 if transfer else 0
    sample = sorted(
        (digest(family + "|" + ticket), family, ticket, mids)
        for family, ticket, mids in data["topics"][split]
        if len(mids) > 1
    )[start_at : start_at + 32]
    if len(sample) != 32 or len(PROMPTS) != 8:
        raise ValueError("sample changed")
    for i, (key, family, ticket, mids) in enumerate(sample):
        for j, goal in enumerate((CHECK if check else TRANSFER if transfer else PROMPTS)[i % 8]):
            target = mids[-1] if j else mids[0]
            req = Inquiry(
                planner="auto" if arm == "hybrid" else "model" if planner else "local",
                project_id=data["projects"][family],
                subject=ticket,
                goal=goal,
                max_steps=1,
                focus="locate",
            )
            start = time.perf_counter()
            value = investigate(store, data["workspace"], req, planner)
            timings.append((time.perf_counter() - start) * 1000)
            if len(value["trace"]) != 1 or len(value["evidence"]) > 1:
                raise ValueError("not a one-step response")
            selected = value["trace"][0]["tool"]
            if selected not in {"locate_first", "locate_last"}:
                raise ValueError("unexpected tool")
            hit = False
            if value["evidence"]:
                (row,) = value["evidence"]
                mid = row["meeting_id"]
                if ticket not in names(row["text"]) or ticket not in names(
                    data["documents"][mid][row["ref"]]
                ):
                    raise ValueError("citation does not include the ticket")
                hit = mid == target
            counts.update(
                total=1,
                hits=int(hit),
                earliest=int(not j and hit),
                latest=int(j and hit),
                calls=value["planner"]["calls"] if arm in ("model", "hybrid") else 0,
                fallback=int(value["planner"]["fallback"]),
                documents=value["coverage"]["documents_read"],
            )
            counts[selected] += 1
            details.append([key, j, selected, hit])
    result = {
        "fingerprint": digest(str([row[:2] for row in details])),
        "counts": dict(counts),
        "p50_ms": round(statistics.median(timings), 2),
        "p95_ms": round(sorted(timings)[math.ceil(0.95 * len(timings)) - 1], 2),
    }
    print(split, arm, result, flush=True)
    return {"summary": result, "details": details}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model-dir", type=Path)
    p.add_argument("--transfer", action="store_true")
    p.add_argument("--release", action="store_true")
    p.add_argument(
        "--gate", action="store_true", help="Run both earlier banks and a new 32-ticket slice."
    )
    args = p.parse_args()
    source = json.loads((WORK / "topics.json").read_text())
    choices = {"latest": MostRecent(), "local": None}
    if args.release:
        args.gate = True
    if args.model_dir:
        from meeting_agent.studio.local_planner import LocalPlanner

        planner = LocalPlanner(args.model_dir)
        choices = {"hybrid": planner, "model": planner} if args.gate else {"model": planner}
    s = Store(WORK / "topics.sqlite")
    try:
        phases = (
            [(False, False, "gate1"), (True, False, "gate2"), (False, True, "gate3")]
            if args.gate
            else [(args.transfer, False, "route3" if args.transfer else "route2")]
        )
        for transfer, check, prefix in phases:
            for arm, chooser in choices.items():
                if args.release and arm in {"latest", "model"}:
                    continue
                if args.gate and not check and arm in {"latest", "model"}:
                    continue
                for split in ("dev", "test"):
                    response = run(s, source, split, arm, chooser, transfer, check)
                    label = prefix.replace("gate", "release") if args.release else prefix
                    target = WORK / f"{label}-{split}-{arm}.json"
                    if target.exists():
                        if json.loads(target.read_text())["details"] != response["details"]:
                            raise ValueError("preserve original evaluation")
                    else:
                        with target.open("x") as f:
                            json.dump(response, f)
    finally:
        s.close()
