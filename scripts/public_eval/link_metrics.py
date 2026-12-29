"""One frozen choice, two fixed references and strict denominators."""

from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats, within


def relation(s):
    return s["by_kind"]["C"][0]


def role(s):
    return s["by_kind"]["T"][0]


def decide(rows, earlier):
    chosen = stats(rows, "candidate")
    common = [r for r in rows if r["label"] in ("A", "R") and r["other"] == r["label"]]
    costs = {k: sum(r[k + "_calls"] for r in rows) for k in ("base", "current", "candidate")}
    checks = {}
    for k in ("base", "current"):
        origin = stats(rows, k)
        nt, nc = role(chosen), relation(chosen)
        ot, oc = role(origin), relation(origin)
        checks[k] = {
            "overall": chosen["miss"] < origin["miss"],
            "total_errors": chosen["errors"] < origin["errors"],
            "target": nt + nc < ot + oc,
            "role": nt <= ot,
            "cause": nc <= oc,
            "implicit": chosen["types"]["暗因"][0] <= origin["types"]["暗因"][0],
            "false_budget": within(chosen, origin),
            "retained": 100 * (origin["usable"] - chosen["usable"]) <= 2 * origin["n"],
            "shared": within(stats(common, "candidate"), stats(common, k)),
            "calls": costs["candidate"] <= costs[k],
        }
    require(set(earlier) == {"first", "second", "third"}, "missing historical panel")
    checks["earlier"] = {k: within(a["candidate"], a["base"]) for k, a in earlier.items()}
    selected = "candidate" if all(all(row.values()) for row in checks.values()) else "current"
    return {
        "release": selected,
        "gate": checks,
        "calls": costs,
        "shared": {k: stats(common, k) for k in costs},
    }
