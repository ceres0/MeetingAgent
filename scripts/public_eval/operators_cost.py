"""Same-process, order-balanced service costs with replayed first answers only.

The timing ledger is measured once locally after generation and review. Public
checks recompute its summaries, without assuming comparable hardware latency.
"""

import argparse
import sys
from contextlib import contextmanager
from time import perf_counter_ns, process_time_ns
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import (
    operators_ledger as ledger,
)
from scripts.public_eval import (
    operators_report as report,
)
from scripts.public_eval import (
    operators_service as service,
)
from scripts.public_eval import (
    operators_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.turns_cost import stats, unroll

PLAN = PUBLIC / "operators-cost.md"
TIMINGS = PUBLIC / "operators-microseconds.json"
OUT = PUBLIC / "operators-cost.json"


def methods(chosen):
    require(chosen in ("previous", *service.ARMS), "unknown release")
    return list(
        dict.fromkeys(
            [
                "previous",
                service.ARMS[0],
                "keep_stops",
                "mid_fixed",
                "flat",
                "uniform",
                "joint",
                "exhaustive",
                chosen,
            ]
        )
    )


def order(arms, index, block):
    k = (index + block) % len(arms)
    return arms[k:] + arms[:k]


@contextmanager
def setting(mode):
    # The CLI is single threaded. Do not expose these switches through an API.
    initial = "off" if mode == "previous" else service.ARMS[0]
    with patch.multiple(clause_policy, GUARD=initial, RECOVER=initial != "off"), service.arm(mode):
        yield


def measure():
    chosen = load(report.OUT)["selected"]
    require(__version__ == "1.94.0" and not TIMINGS.exists(), "must be run once in shipping tree")
    service.check("delivery")
    replies = ledger.load_results(chosen)[0]
    rows = load(wire.PACK)
    require(sha(canonical(rows)) == load(wire.GRADE)["pack"], "wrong prompts")
    units = rows["rows"]
    arms = methods(chosen)
    receipts = {
        k: v["actions"]
        for side in ("previous", "candidate")
        for k, v in load(service.target(side))["results"].items()
        if k in arms
    }
    n = len(units)
    require(
        n == len(replies) and all(len(receipts[m]) == n for m in arms), "wrong number of requests"
    )

    def one(position, m):
        size = len(replies[position]["statements"])
        with setting(m):
            wall = perf_counter_ns()
            cpu = process_time_ns()
            actual = service.engine.one(units[position], size, m)
            cost = process_time_ns() - cpu
            elapsed = perf_counter_ns() - wall
        require(actual == receipts[m][position], "service decision changed")
        return [round(elapsed / 1000), round(cost / 1000)]

    warm = [i for i, r in enumerate(replies) if r["previous"] == "ok" and r["statements"]][:4]
    for mode in arms:
        for index in warm:
            one(index, mode)
    observations = []
    for block in range(len(arms)):
        samples = []
        for i in range(n):
            samples.append([one(i, m) for m in order(arms, i, block)])
        observations.append(samples)
        print(block + 1, len(arms), n, flush=True)
    save(
        TIMINGS,
        dict(
            version=__version__,
            python=list(sys.version_info[:3]),
            plan=sha(PLAN.read_bytes()),
            study=sha(report.DELIVERY.read_bytes()),
            arms=arms,
            warm=warm,
            blocks=observations,
        ),
    )


def summarize():
    data = load(TIMINGS)
    release = load(report.DELIVERY)
    chosen = release["selected"]
    arms = methods(chosen)
    n = release["count"]
    require(
        data["plan"] == sha(PLAN.read_bytes())
        and data["version"] == release["version"]
        and data["arms"] == arms
        and data["study"] == sha(report.DELIVERY.read_bytes()),
        "changed timing basis",
    )
    replies = ledger.load_results(chosen)[0]
    require(len(replies) == n, "missing requests")
    valid = [i for i, q in enumerate(replies) if q["previous"] == "ok" and q["statements"]]
    require(valid[:4] == data["warm"], "invalid warmup")
    times = unroll(data["blocks"], n, arms)
    groups = {"all": list(range(n)), "readable": valid}
    groups["single"] = [i for i in valid if len(replies[i]["statements"]) == 1]
    groups["multiple"] = [i for i in valid if len(replies[i]["statements"]) > 1]
    return dict(
        ledger=sha(TIMINGS.read_bytes()),
        measured=n * len(arms) ** 2,
        settings=arms,
        warmups=len(data["warm"]) * len(arms),
        groups={k: stats(times, v) for k, v in groups.items() if v},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--measure", action="store_true")
    capture = p.parse_args().measure
    if capture:
        measure()
    table = summarize()
    if capture:
        save(OUT, table)
    require(table == load(OUT), "different timing report")
    print(table["measured"], table["groups"]["all"])
