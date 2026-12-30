"""Describe the uncertainty of paired rate differences by whole meeting cluster.

This supplementary report never selects a candidate. A conditional empirical
resampling distribution does not certify the population false-positive rate.
"""

import argparse
from collections import defaultdict
from math import ceil
from random import Random

from scripts.public_eval import (
    operators_gate as gate,
)
from scripts.public_eval import (
    operators_ledger as ledger,
)
from scripts.public_eval import (
    operators_report as report,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "operators-intervals.json"
PLAN = PUBLIC / "operators-intervals.md"
DRAWS = 5000
SEED = 1938051
REFERENCE = (
    "old",
    "previous",
    "flat",
    "uniform",
    "uniform_high",
    "recover_only",
    "fixed_both",
    "base_only",
    "joint",
    "joint_low",
    "joint_high",
    "no_router",
    "compared",
    "single",
    "single_low",
    "single_high",
    "cautious_fixed",
    "mid_fixed",
    "wide_fixed",
    "keep_stops",
    "no_grammar",
    "no_direct",
    "no_context_gate",
)


def clusters(replies):
    groups = defaultdict(list)
    for response in replies:
        groups[response["record"]["cluster"]].extend(response["statements"])
    require(len(groups) > 1, "need independent groups")
    return [groups[k] for k in sorted(groups)]


def repeated(count, draws=DRAWS):
    rng = Random(SEED)
    # Use the same indices for each method, label subset and reference.
    return [[int(rng.random() * count) for _ in range(count)] for _ in range(draws)]


def vector(group, candidate, base, both):
    risk = valid = miss = false = 0
    for row in group:
        label = row["label"]
        if both and row["other"] != label:
            continue
        cut = int(row[candidate] == "stop") - int(row[base] == "stop")
        if label == "A":
            valid += 1
            false += cut
        elif label == "R":
            risk += 1
            miss -= cut
    return risk, valid, miss, false


def band(values):
    if not values:
        return None
    ordered = sorted(values)
    return [round(ordered[ceil(len(ordered) * p / 1000) - 1], 4) for p in (25, 500, 975)]


def paired(groups, draws, candidate, baseline, both):
    blocks = [vector(group, candidate, baseline, both) for group in groups]
    totals = list(map(sum, zip(*blocks, strict=True)))
    misses = []
    false_alarms = []
    within = improved = together = 0
    for draw in draws:
        r = a = m = f = 0
        for k in draw:
            rr, aa, mm, ff = blocks[k]
            r += rr
            a += aa
            m += mm
            f += ff
        if not a or not r:
            continue
        misses.append(100 * m / r)
        false_alarms.append(100 * f / a)
        within += 100 * f <= 2 * a
        improved += m < 0
        together += m < 0 and 100 * f <= 2 * a
    return dict(
        total=totals,
        contributing=sum(bool(x[2] or x[3]) for x in blocks),
        eligible=len(misses),
        miss_pp=band(misses),
        false_pp=band(false_alarms),
        within_budget=within,
        fewer_misses=improved,
        joint=together,
    )


def compute():
    table = load(report.OUT)
    groups = clusters(ledger.load_results()[0])
    draws = repeated(len(groups))
    rows = {}
    for both in (False, True):
        metric = "shared" if both else "scores"
        base = table[metric]
        results = {}
        for method in gate.ARMS:
            results[method] = {}
            for ref in REFERENCE:
                obs = paired(groups, draws, method, ref, both)
                a, b = base[method], base[ref]
                require(
                    obs["total"]
                    == [a["R"], a["A"], a["miss"] - b["miss"], a["false"] - b["false"]],
                    "wrong endpoints",
                )
                results[method][ref] = obs
        rows[metric] = results
    return dict(
        study=sha(report.OUT.read_bytes()),
        plan=sha(PLAN.read_bytes()),
        draws=DRAWS,
        seed=SEED,
        clusters=len(groups),
        selected=table["selected"],
        paired=rows,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    data = compute()
    if a.write:
        save(OUT, data)
    require(data == load(OUT), "intervals changed")
    print(data["clusters"], data["paired"]["scores"][gate.ARMS[0]]["previous"])
