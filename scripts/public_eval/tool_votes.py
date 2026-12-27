"""Paired evidence directions. No method sees the target dates, meeting ids or tags."""

import argparse
import json
import math
import os
import random
import statistics
import time
from collections import Counter

from meeting_agent.storage import Store
from meeting_agent.studio.inquiry import Inquiry, Investigation, investigate
from scripts.public_eval.blind_sources import PUBLIC, load
from scripts.public_eval.blind_topics import CORPUS, SERIES, SPACE
from scripts.public_eval.claim_local import MODEL
from scripts.public_eval.sources import digest
from scripts.public_eval.tool_frontier import PROBES
from scripts.public_eval.tool_goals import BANKS

ARMS = ("first", "last", "both", "local", "rule", "auto", "model")
OUT = PUBLIC / "tool-votes.json"


class Fixed(Investigation):
    tool = None

    def choose(self, options):
        if {x.tool for x in options} != {"locate_first", "locate_last"}:
            raise ValueError("unexpected menu")
        return next((x for x in options if x.tool == self.tool), options[0]), "fixed"


class First(Fixed):
    tool = "locate_first"


class Last(Fixed):
    tool = "locate_last"


def trial(store, setup, topic, arm, goal, index, model):
    _, subject, kind, days = topic
    wide = arm == "both"
    agent = {"first": First, "last": Last, "rule": Fixed}.get(arm, Investigation)
    planner = model if arm in {"auto", "model"} else (object() if agent != Investigation else None)
    request = Inquiry(
        project_id=setup["project"],
        goal=goal,
        subject=subject,
        focus="timeline" if wide else "locate",
        planner="model" if arm == "model" else "local" if arm in {"both", "local"} else "auto",
        max_steps=1,
    )
    start = time.perf_counter()
    result = investigate(store, SPACE, request, planner, strategy=agent)
    ms = round((time.perf_counter() - start) * 1000, 4)
    c = result["coverage"]
    r = result["planner"]
    if (
        not result["read_only"]
        or result["project_id"] != setup["project"]
        or c["meetings"] != len(setup["dates"])
        or c["steps"] > 1
        or c["documents_read"] > (2 if wide else 1)
        or len(result["evidence"]) > (2 if wide else 1)
        or kind != "repeat"
        or len(days) < 2
    ):
        raise ValueError("wrong cost or scope")
    got = set()
    for v in result["evidence"]:
        date = v["meeting_date"]
        if (
            setup["dates"].get(date) != v["meeting_id"]
            or date not in days
            or not (
                subject in v["text"].casefold()
                or v.get("kind") == "label"
                and subject in (v.get("speaker") or "").casefold()
            )
        ):
            raise ValueError("wrong evidence")
        got.add(date)
    target = days[-1] if index else days[0]
    if r["calls"] and arm not in {"model", "auto"}:
        raise ValueError("unexpected model vote")
    return {
        "hit": int(target in got),
        "incorrect": int(bool(got) and target not in got),
        "empty": int(not got),
        "calls": r["calls"],
        "fallback": int(r["fallback"]),
        "read": c["documents_read"],
        "steps": c["steps"],
        "ms": ms,
    }


def run(team):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("local model only")
    from meeting_agent.studio.local_planner import LocalPlanner

    dest = CORPUS / f"votes-{team}.json"
    if dest.exists():
        raise ValueError("keep first trial")
    setup = load(CORPUS / (team + ".json"))
    if digest(json.dumps(setup["questions"])) != PROBES[team]:
        raise ValueError("different tasks")
    model = LocalPlanner(MODEL)
    topics = [q for q in setup["questions"] if q[2] == "repeat"]
    prompts = BANKS[team]
    if len(topics) != 48 or len(prompts) != 24:
        raise ValueError("wrong size")
    store = Store(CORPUS / "public.sqlite")
    results = []
    try:
        rng = random.Random(362927)
        for i, topic in enumerate(topics):
            for direction, goal in enumerate(prompts[i % len(prompts)]):
                row = {"id": digest(topic[0] + goal), "direction": direction, "family": i % 24}
                for arm in rng.sample(ARMS, len(ARMS)):
                    row[arm] = trial(store, setup, topic, arm, goal, direction, model)
                results.append(row)
            if i % 12 == 11:
                print(team, i + 1, flush=True)
    finally:
        store.close()
    dest.write_text(json.dumps(results))


def summarize(team):
    rows = load(CORPUS / f"votes-{team}.json")
    result = {"input": digest(str([row["id"] for row in rows])), "arms": {}, "paired": {}}
    for arm in ARMS:
        times = [v[arm]["ms"] for v in rows]
        stats = Counter()
        for row in rows:
            x = row[arm]
            stats.update({k: v for k, v in x.items() if k != "ms"})
            stats.update(
                total=1, first=x["hit"] * (1 - row["direction"]), last=x["hit"] * row["direction"]
            )
        stats["both_correct"] = sum(
            a[arm]["hit"] * b[arm]["hit"] for a, b in zip(rows[::2], rows[1::2], strict=True)
        )
        stats["p50_ms"] = round(statistics.median(times), 2)
        stats["p95_ms"] = round(sorted(times)[math.ceil(0.95 * len(times)) - 1], 2)
        result["arms"][arm] = dict(stats)
    voted = [r for r in rows if r["auto"]["calls"]]
    result["voted_only"] = {arm: sum(r[arm]["hit"] for r in voted) for arm in ("rule", "auto")}
    if any(r["auto"]["hit"] != r["rule"]["hit"] for r in rows if not r["auto"]["calls"]):
        raise ValueError("mismatched non-voting decisions")
    for before in ("local", "rule"):
        for after in ("auto", "model"):
            gains = [v[after]["hit"] - v[before]["hit"] for v in rows]
            result["paired"][f"{before}-{after}"] = {
                "gain": gains.count(1),
                "loss": gains.count(-1),
                "same": gains.count(0),
                "phrase_gains": len(
                    {
                        (v["family"], v["direction"])
                        for v, g in zip(rows, gains, strict=True)
                        if g > 0
                    }
                ),
                "phrase_losses": len(
                    {
                        (v["family"], v["direction"])
                        for v, g in zip(rows, gains, strict=True)
                        if g < 0
                    }
                ),
            }
    return result


def verify(data):
    assert len({q for bank in BANKS.values() for pair in bank for q in pair}) == 96
    for team in SERIES:
        group = data[team]
        assert set(group["arms"]) == set(ARMS)
        for arm, c in group["arms"].items():
            assert c["total"] == 96 == c["hit"] + c["incorrect"] + c["empty"]
            assert c["first"] + c["last"] == c["hit"]
            assert c["both_correct"] <= min(c["first"], c["last"]) <= 48
            assert 0 <= c["fallback"] <= c["calls"] <= c["steps"] <= 96
            if arm not in {"auto", "model"}:
                assert c["calls"] == 0
            assert c["read"] <= c["steps"] * (2 if arm == "both" else 1)
        for arm in ("rule", "auto"):
            voted = group["voted_only"][arm]
            assert voted <= group["arms"]["auto"]["calls"]
            assert (
                group["arms"][arm]["hit"] - voted
                == group["arms"]["auto"]["hit"] - group["voted_only"]["auto"]
            )
        for pair, delta in group["paired"].items():
            a, b = pair.split("-")
            assert (
                delta["gain"] - delta["loss"] == group["arms"][b]["hit"] - group["arms"][a]["hit"]
            )
            assert delta["gain"] + delta["loss"] + delta["same"] == 96
            assert delta["phrase_gains"] <= delta["gain"] <= 2 * delta["phrase_gains"]
            assert delta["phrase_losses"] <= delta["loss"] <= 2 * delta["phrase_losses"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", choices=SERIES)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.run:
        run(args.run)
    else:
        data = {team: summarize(team) for team in SERIES} if args.write else load(OUT)
        verify(data)
        if args.write:
            OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print("Verified single-direction agent opportunities and evidence budgets.")
