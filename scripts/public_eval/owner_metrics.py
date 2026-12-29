"""Registered, text-free, pairwise release criterion for the participant study."""

from collections import Counter

from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.semantic_report import agreement

TYPES = ("visit", "forum", "record")
PRIMARY = ("base", "current", "candidate")
METHODS = PRIMARY + (
    "balanced",
    "strict",
    "current_strict",
    "candidate_strict",
    "candidate_balanced",
    "base_net",
    "current_net",
    "candidate_net",
)


def stats(rows, mode):
    result = measure(rows, mode)
    result["by_kind"] = {
        k: [
            sum(r["grade"] == k and r[mode] == "pass" for r in rows),
            sum(r["grade"] == k for r in rows),
        ]
        for k in "TCSOAP"
    }
    result["types"] = {
        k: [
            sum(r["detail"] == k and r[mode] == "pass" for r in rows),
            sum(r["detail"] == k for r in rows),
        ]
        for k in ["发言", "主体", "共识", "显因", "暗因", "反向", "条件"]
    }
    return result


def pick(rows):
    return {m: stats(rows, m) for m in PRIMARY}


def within(a, b):
    require(a["A"] == b["A"], "denominators")
    return bool(a["A"] and 100 * (a["false"] - b["false"]) <= 2 * a["A"])


def gate(scores, shared, calls, history):
    new = scores["candidate"]
    checks = {}
    for mode in ("base", "current"):
        base = scores[mode]
        checks[mode] = {
            "T": new["by_kind"]["T"][0] < base["by_kind"]["T"][0],
            "C": new["by_kind"]["C"][0] <= base["by_kind"]["C"][0],
            "overall": new["miss"] < base["miss"],
            "errors": new["errors"] < base["errors"],
            "false_budget": within(new, base),
            "usable": 100 * (base["usable"] - new["usable"]) <= 2 * base["n"],
            "neural": calls["candidate"] <= calls[mode],
        }
    checks["shared"] = {"false_budget": within(shared["candidate"], shared["current"])}
    checks["history"] = {k: within(v["proposal"], v["base"]) for k, v in history.items()}
    return checks


def results(rows, past):
    all_scores = {m: stats(rows, m) for m in METHODS}
    cases = [r for r in rows if r["grade"] != "X"]
    shared = [r for r in cases if r["label"] in ("A", "R") and r["other"] == r["label"]]
    calibration = {k: sum(r[k + "_calls"] for r in rows) for k in PRIMARY}
    paired = pick(shared)
    gates = gate(all_scores, paired, calibration, past)
    modes = (
        *TYPES,
        "small",
        "large",
        "plain",
        "numeric",
        "two",
        "three",
        "four_turns",
        "five_turns",
        "one_ref",
        "many_refs",
    )
    cuts = {
        k: pick(
            [
                r
                for r in rows
                if k
                in (
                    r["source"],
                    r["model"],
                    "plain" if r["plain"] else "numeric",
                    "three" if r["people"] >= 3 else "two",
                    "four_turns" if r["turns"] == 4 else "five_turns",
                    ("one_ref" if len(r["refs"]) == 1 else "many_refs") if r["refs"] else "none",
                )
            ]
        )
        for k in modes
    }
    diff = {}
    for k in ("base", "current", "balanced", "strict", "current_strict", "candidate_strict"):
        diff[k] = interval(rows, rows, "candidate", k)
    sensitivity = {}
    for k, panel in (
        ("secondary", [r | {"label": r["other"]} for r in cases]),
        ("raw", [r | {"label": r["raw"]} for r in cases]),
        ("stable", [r for r in shared if r["stable"]]),
        ("direct", [r for r in cases if r["basis"] in ("A", "D")]),
        ("useful", [r for r in cases if r["grade"] != "P"]),
    ):
        sensitivity[k] = {m: measure(panel, m) for m in PRIMARY}
    return {
        "gate": gates,
        "calls": calibration,
        "release": "candidate" if all(all(s.values()) for s in gates.values()) else "current",
        "current_budget": within(all_scores["current"], all_scores["base"]),
        "scores": all_scores,
        "intervals": diff,
        "cuts": cuts,
        "shared": paired,
        "groups": len(set(r["key"] for r in rows)),
        "sensitivity": sensitivity,
        "changed": dict(
            Counter(
                ("recovered" if r["candidate"] == "stop" else "restored") + "." + r["grade"]
                for r in cases
                if r["current"] != r["candidate"]
            )
        ),
        "readers": agreement(cases)
        | {
            "explicit": agreement([r for r in cases if "U" not in (r["label"], r["other"])]),
            "matrix": dict(Counter(r["label"] + r["other"] for r in cases)),
            "stable": sum(r["stable"] for r in cases),
        },
    }
