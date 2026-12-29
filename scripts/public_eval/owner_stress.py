"""Bounds when readers disagree. Never changes a label or the registered gate."""

import argparse
from collections import Counter
from fractions import Fraction

from scripts.public_eval import owner_report
from scripts.public_eval.cross_capacity import analysis
from scripts.public_eval.cross_confidence import uncertainty
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DEST = PUBLIC / "owner-stress.json"


def delta(r, baseline):
    # Each new stop increases the false-stop rate for supported items
    # or reduces the miss rate for risks by the same signed numerator.
    return int(r["candidate"] == "stop") - int(r[baseline] == "stop")


def bounds(rows, baseline, label, include_uncertain=False):
    required, flexible = [], []
    for r in rows:
        a, b = r["label"], r["other"]
        if a == "X" or (a == "U" and not include_uncertain):
            continue
        if a == b == label:
            required.append(delta(r, baseline))
        elif a != b or a == "U":
            flexible.append(delta(r, baseline))

    def extreme(reverse):
        n, v = len(required), sum(required)
        choices = [Fraction(v, n)] if n else []
        # For each possible denominator the k smallest/largest changes
        # give the minimum/maximum possible numerator of the paired contrast.
        for x in sorted(flexible, reverse=reverse):
            n += 1
            v += x
            choices.append(Fraction(v, n))
        if not choices:
            return None
        return round(float(100 * (max(choices) if reverse else min(choices))), 4)

    return {"fixed": len(required), "free": len(flexible), "pp": [extreme(False), extreme(True)]}


def jackknife(rows, baseline):
    groups = {r["key"] for r in rows}
    admitted = Counter()
    at_risk = Counter()
    for g in groups:
        risk = [delta(r, baseline) for r in rows if r["label"] == "R" and r["key"] != g]
        supported = [delta(r, baseline) for r in rows if r["label"] == "A" and r["key"] != g]
        if not risk or not supported:
            continue
        admitted["evaluable"] += 1
        admitted["miss_reduced"] += sum(risk) > 0
        admitted["within_budget"] += 100 * sum(supported) <= 2 * len(supported)
        at_risk[sum(risk)] += 1
    return {
        "groups": len(groups),
        **admitted,
        "net_fewer_misses": {str(k): v for k, v in at_risk.items()},
    }


def contrast(rows, before, after):
    view = [
        r
        | {
            "candidate": r[after],
            "candidate_notice": r[after + "_notice"],
            "new_strict": r[after + "_strict"],
            "size": r["model"],
        }
        for r in rows
    ]
    same_cost = analysis([r | {"base": r[before]} for r in view])
    same_cost["returned_outside_pool"] = dict(
        Counter(
            r["label"]
            for r in view
            if r[before] == "stop" and r["candidate"] == "pass" and r["label"] != "X"
        )
    )
    return {
        "equal_capacity": same_cost,
        "leave_one_out": jackknife(view, before),
        "ambiguity": {
            key: {
                "miss_reduction": bounds(view, before, "R", mode),
                "false_increase": bounds(view, before, "A", mode),
            }
            for key, mode in (("disputed", False), ("including_uncertain", True))
        },
        **uncertainty(view, before),
    }


def calculate():
    rows = owner_report.data()
    stats = {}
    for group in sorted({k for r in rows for k in (r["grade"], r["detail"]) if k and k != "X"}):
        targets = [r for r in rows if group in (r["grade"], r["detail"])]
        stats[group] = {
            "n": len(targets),
            "secondary": dict(Counter(r["other"] for r in targets)),
            "stable_risk": sum(r["stable"] and r["other"] == "R" for r in targets),
        }
    return {
        "inputs": sha(owner_report.REPORT.read_bytes()),
        "by_primary": stats,
        "pairs": {
            old + "." + new: contrast(rows, old, new)
            for old, new in (("base", "current"), ("base", "candidate"), ("current", "candidate"))
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    results = calculate()
    if args.write:
        save(DEST, results)
    require(load(DEST) == results, "sensitivity changed")
    for k, v in results["pairs"].items():
        print(k, v["leave_one_out"], v["tipping"], v["ambiguity"])
