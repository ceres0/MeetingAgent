"""Blind comparison with a cumulative, integer false-withdrawal budget."""

from collections import Counter

from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.semantic_report import agreement

METHODS = (
    "base",
    "first",
    "candidate",
    "strict",
    "balanced",
    "first_strict",
    "new_strict",
    "new_balanced",
    "structure",
    "base_net",
    "first_net",
    "candidate_net",
)
PRIMARY = ("base", "first", "candidate")
SOURCES = ("record", "team", "trade")
STEPS = ("quote", "align", "paths", "score")


def counts(rows, mode):
    stats = measure(rows, mode)
    return stats | {
        "useful": sum(r["grade"] == "A" and r[mode] == "pass" for r in rows),
        "partial": sum(r["grade"] == "P" and r[mode] == "pass" for r in rows),
        "miss_by_type": {
            g: sum(r["grade"] == g and r[mode] == "pass" for r in rows) for g in "TCSO"
        },
        "risk_by_type": {g: sum(r["grade"] == g for r in rows) for g in "TCSO"},
        "warned_risk": sum(r["label"] == "R" and r[mode + "_notice"] for r in rows),
    }


def gate(new, prior):
    require(
        all(new[k] == prior[k] for k in ("A", "R", "U", "X", "n", "risk_by_type")),
        "paired results required",
    )
    require(new["A"] > 0 and new["R"] > 0, "absent class")
    a, b = new["miss_by_type"], prior["miss_by_type"]
    return {
        "miss": new["miss"] < prior["miss"],
        "false_budget": 100 * (new["false"] - prior["false"]) <= 2 * new["A"],
        "cost": new["errors"] < prior["errors"],
        "usable": 100 * (prior["usable"] - new["usable"]) <= 2 * new["n"],
        "separate": all(a[k] <= b[k] for k in "TC"),
        "combined": a["T"] + a["C"] < b["T"] + b["C"],
    }


def subset(rows):
    return {m: counts(rows, m) for m in PRIMARY}


def sensitivity(rows):
    relevant = [r for r in rows if r["label"] != "X"]
    info = agreement(relevant)
    info["matrix"] = dict(Counter(r["label"] + r["other"] for r in relevant))
    info["identified"] = agreement([r for r in relevant if "U" not in (r["label"], r["other"])])
    info["orders_match"] = sum(r["consistent"] for r in relevant)
    shared = [r for r in relevant if r["label"] in "AR" and r["label"] == r["other"]]
    # A single A/R model call cannot ground subtype or answer utility.
    # Report only overall errors under the alternate labels.
    result = {}
    for k, source in (
        ("secondary", [r | {"label": r["other"]} for r in relevant]),
        ("raw", [r | {"label": r["raw"]} for r in relevant]),
        ("shared", shared),
        ("stable", [r for r in shared if r["consistent"]]),
        ("direct", [r for r in relevant if r["basis"] in ("A", "D")]),
        ("full", [r for r in relevant if r["grade"] != "P"]),
    ):
        result[k] = {m: measure(source, m) for m in PRIMARY}
    return result | {"agreement": info}


def report(rows, second=False):
    scores = {m: counts(rows, m) for m in METHODS}
    usage = {m: sum(r[m + "_calls"] for r in rows) for m in PRIMARY}
    checks = {m: gate(scores["candidate"], scores[m]) for m in ("base", "first")}
    no_more = usage["candidate"] <= min(usage["base"], usage["first"])
    passed = no_more and all(all(k.values()) for k in checks.values())
    keep = gate(scores["first"], scores["base"])["false_budget"]
    choose = "candidate" if passed else "first" if keep else "base"
    intervals = {
        m: interval(rows, rows, "candidate", m)
        for m in ("base", "first", "strict", "balanced", "new_strict", "structure")
    }
    slices = {}
    for source in (
        *SOURCES,
        "small",
        "large",
        "relation",
        "role",
        "digits",
        "plain",
        "three",
        "two",
        "long",
        "short",
        "single",
        "several",
    ):
        selected = [
            r
            for r in rows
            if source
            in (
                r["source"],
                r["size"],
                r["ask"],
                "plain" if r["plain"] else "digits",
                "three" if r["people"] >= 3 else "two",
                "long" if r["turns"] >= 6 else "short",
                ("several" if len(r["refs"]) > 1 else "single") if r["refs"] else "none",
            )
        ]
        slices[source] = subset(selected)
    issues = {}
    for m in ("base", "first"):
        issues[m] = dict(
            Counter(
                ("added" if r["candidate"] == "stop" else "restored")
                + "."
                + r["issue"]
                + "."
                + r["grade"]
                for r in rows
                if r[m] != r["candidate"]
            )
        )
    evidence = {}
    for m in ("base", "first"):
        for delta in ("recovered", "lost"):
            x = [
                r
                for r in rows
                if r["label"] == "R"
                and r[m] != r["candidate"]
                and (r["candidate"] == "stop") == (delta == "recovered")
            ]
            evidence[m + "_" + delta] = {"n": len(x), "clusters": len({r["key"] for r in x})}
    runs = {k: dict(Counter(v for r in rows for v in r[k])) for k in ("auto", "scan")}
    results = {
        "scores": scores,
        "gate": checks,
        "previous_budget": keep,
        "release": choose,
        "calls": usage,
        "no_more": no_more,
        "intervals": intervals,
        "clusters": len({r["key"] for r in rows}),
        "cuts": slices,
        "issues": issues,
        "differences": evidence,
        "checks": runs,
    }
    if second:
        results["sensitivity"] = sensitivity(rows)
    return results
