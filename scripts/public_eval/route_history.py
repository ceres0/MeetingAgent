"""Measure changed product actions, not just raw classifier hits on old material."""

import json
from collections import Counter

from meeting_agent.studio.evidence_router import CUTOFF, RELIABILITY, choose
from meeting_agent.studio.qualifiers import changes, margin, pooled
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_modes import arm
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.route_development import DATA, groups
from scripts.public_eval.route_experiment import review

GRID = (1, 2, 3, 4, 5, 6)
MARGIN = 5


def fixed(issue, source, claim, cut=MARGIN):
    # The scalar strategy only thresholds the learned portion of the old
    # strict policy. Explicit date, identity and metric alerts remain active.
    if issue not in {
        "qualifier_plan",
        "qualifier_forecast",
        "qualifier_bound",
        "qualifier_capacity",
    }:
        return issue
    return issue if margin(pooled(changes(source, claim, scoped=True))) >= cut else "pass"


def accept(a, b):
    return 100 * (b["false"] - a["false"]) <= 2 * a["A"]


def base(rows):
    bands = groups(rows)
    bands.update(six=[r for r in bands["retest"] if r["domain"] == "issuer"])
    results = {}
    for label, pop in bands.items():
        methods = {k: numbers(pop, k) for k in ("before", "strict", "auto", "full")}
        trials = {str(c): numbers(pop, "score" + str(c)) for c in GRID}
        results[label] = {
            "methods": methods,
            "grid": {
                k: [a["miss"], a["false"], a["usable"], accept(methods["before"], a)]
                for k, a in trials.items()
            },
            "auto_new": dict(
                Counter(r["label"] for r in pop if r["auto"] != "pass" and r["strict"] == "pass")
            ),
            "notices": dict(
                Counter(r["label"] for r in pop if r["auto"] == "pass" and r["auto_notice"])
            ),
        }
    return results


def main():
    rows = load(DATA)
    report = review(rows)
    if report != load(PUBLIC / "route-calibration.json") or report["weights"] != RELIABILITY:
        raise ValueError("refit mismatch")
    auto = []
    full = []
    for batch in ("archive", "bridge", "sealed", "long"):
        auto.extend(arm(batch, False)[0])
        full.extend(arm(batch, True)[0])
    for d, p, q in zip(rows, auto, full, strict=True):
        if any(
            d[k] != p[k] or p[k] != q[k]
            for k in ("id", "key", "model", "label", "source", "claim", "status")
        ):
            raise ValueError("different original inputs")
        d.update(
            auto=p["before"],
            full=q["before"],
            auto_notice=p["notice"],
            full_notice=q["notice"],
            before_notice=d["notice"],
            strict_notice=False,
        )
        if d["before"] != "pass" and not d["auto"] == d["full"] == d["before"]:
            raise ValueError("hard check relaxed")
        if d["strict"] != "pass" and d["full"] == "pass":
            raise ValueError("manual option relaxed")
        if d["before"] == "pass":
            action = choose(d["source"], d["claim"])
            if (d["auto"] != "pass") != (action.action == "withhold") or (
                action.action == "withhold"
            ) != (d["fitted"] >= CUTOFF):
                raise ValueError("different routing")
        for c in GRID:
            tag = "score" + str(c)
            d[tag] = (
                fixed(d["strict"], d["source"], d["claim"], c)
                if d["before"] == "pass"
                else d["before"]
            )
            d[tag + "_notice"] = False
    result = base(rows)
    for name, a in result.items():
        print(
            name,
            [(k, v["miss"], v["false"], v["usable"]) for k, v in a["methods"].items()],
            a["grid"][str(MARGIN)],
        )
    path = PUBLIC / "route-final-history.json"
    if path.exists() and load(path) != result:
        raise ValueError("changed replay")
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
