"""Recount paired blind decisions, per-tool costs and the pre-registered default gate.

The public record contains no quotes, model answers or natural language notes.
Rates use the same original decisions in every strategy including failures.
"""

from collections import Counter

from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.enterprise_verify import require

FIELDS = (
    "domain",
    "layer",
    "model",
    "copy",
    "short",
    "before",
    "before_notice",
    "old_strict",
    "auto",
    "auto_notice",
    "strict",
    "mode",
    "evidence",
    "tried",
    "eligible",
    "fixed",
    "old_local",
    "new_local",
    "old_nli",
    "new_nli",
    "calls_old",
    "calls_auto",
)
STRATEGIES = ("before", "old_strict", "fixed", "auto", "strict", "old_nli", "new_nli")
TOOLS = {"metric", "quantity", "event", "specificity"}
LABELS = "RAUX"


def decode(table, readings, sample):
    primary = readings["primary"]
    second = readings["second"]
    require(
        len(primary) == len(second) == sample["n"] and len(table) == 2 * len(primary),
        "wrong pair count",
    )
    require(all(len(v) == 2 and set(v) <= set(LABELS) for v in primary + second), "invalid labels")
    values = []
    for i, (entry, a, b) in enumerate(zip(table, "".join(primary), "".join(second), strict=True)):
        r = dict(zip(FIELDS, entry, strict=True), key=i // 2, label=a, other=b)
        require((a == "X") == (b == "X"), "mismatched invalid answer")
        require(
            all(type(r[k]) is bool for k in ("copy", "short", "before_notice", "auto_notice")),
            "invalid status flags",
        )
        require(not (r["copy"] and r["short"]), "copy counted as short")
        require(r["model"] in ("small", "large"), "model")
        for side in ("old_local", "new_local"):
            require(
                type(r[side]) is bool if r["model"] == "small" else r[side] is None,
                "non-shipped rewrite",
            )
        for n in ("calls_old", "calls_auto"):
            require(r[n] in (0, 1), "more than one additional call")
        for mode in STRATEGIES:
            v = r[mode]
            require(
                isinstance(v, str)
                and v.isascii()
                and v.replace("_", "").isalpha()
                and len(v) <= 64,
                "unexpected status",
            )
            require(a != "X" or v != "pass", "invalid response passed")
            r.setdefault(mode + "_notice", False)
        require(
            len(r["tried"]) == len(set(r["tried"])) and set(r["tried"]) <= TOOLS, "invalid routes"
        )
        # For ablation, record the counterfactual confirmations from tools
        # that would have run after the first decisive tool as well.
        require(set(r["eligible"]) <= TOOLS, "unknown evidence")
        require(r["mode"] in ("blocked", "withhold", "remind", "pass"), "decision")
        require(not r["before_notice"] or r["before"] == "pass", "prior warning state")
        require(not r["auto_notice"] or r["auto"] == "pass", "warning state")
        if r["before"] != "pass":
            require(
                r["mode"] == "blocked" and all(r[k] == r["before"] for k in STRATEGIES),
                "previous hard block changed",
            )
        else:
            require(
                (r["mode"] == "withhold") == bool(r["eligible"]) == (r["auto"] != "pass"),
                "unconfirmed action",
            )
            require((r["mode"] == "remind") == r["auto_notice"], "miscounted reminder")
            if r["eligible"]:
                require(
                    r["evidence"] in r["eligible"]
                    and r["tried"]
                    and r["evidence"] == r["tried"][-1],
                    "evidence mismatch",
                )
            if r["mode"] == "withhold" or r["mode"] == "remind" and r["evidence"] == "context":
                require(r["strict"] != "pass", "override drift")
            if r["old_strict"] != "pass":
                require(r["strict"] != "pass", "old strict check weakened")
        require(r["calls_auto"] <= r["calls_old"], "unexpected model escalation")
        values.append(r)
    for r, s in zip(values[::2], values[1::2], strict=True):
        require(
            (r["domain"], r["layer"]) == (s["domain"], s["layer"]) and r["model"] != s["model"],
            "unpaired",
        )
    for field, name in (("domain", "sources"), ("layer", "strata")):
        require(Counter(r[field] for r in values[::2]) == sample[name], "sample allocation")
    ids = readings["basis_only"]
    require(
        len(set(ids)) == len(ids)
        and all(1 <= i <= len(values) and values[i - 1]["label"] == "R" for i in ids),
        "wrong scope exclusion",
    )
    return values


def compact(rows, mode):
    scores = numbers(rows, mode)
    return {k: scores[k] for k in ["R", "miss", "A", "false", "U", "X", "usable", "blocked"]}


def gate(a, b):
    return {
        "fewer_misses": b["miss"] < a["miss"],
        "within_two_points": 100 * (b["false"] - a["false"]) <= 2 * a["A"],
        "lower_equal_cost": b["miss"] + b["false"] < a["miss"] + a["false"],
        "within_short_loss": 100 * (a["usable"] - b["usable"]) <= 2 * a["n"],
    }


def analyze(rows, basis):
    primary = {k: numbers(rows, k) for k in STRATEGIES}
    # Only report alert counts for modes whose actual advisories were recorded.
    for k, scores in primary.items():
        if k not in ("before", "auto"):
            scores.pop("warned")
    groups = {}
    for field in ("domain", "layer", "model"):
        for val in sorted({r[field] for r in rows}):
            g = [r for r in rows if r[field] == val]
            groups[val] = {s: compact(g, s) for s in ("before", "old_strict", "auto", "strict")}
    reads = {}
    for kind in ("second", "consensus", "scope_excluded"):
        copy = []
        for i, r in enumerate(rows, 1):
            lab = r["label"]
            if kind == "second":
                lab = r["other"]
            if (kind == "consensus" and lab != r["other"]) or (
                kind == "scope_excluded" and i in basis
            ):
                lab = "U"
            copy.append(dict(r, label=lab))
        reads[kind] = {k: compact(copy, k) for k in ("before", "auto")}
    ablations = {}
    for k in sorted(TOOLS | {"only_old_alerts"}):
        # Remove a tool and let *all remaining* probes continue, including
        # alternatives which the running product could have skipped.
        cohort = []
        for r in rows:
            active = (
                r["old_strict"] != "pass"
                if k == "only_old_alerts"
                else bool(set(r["eligible"]) - {k})
            )
            cohort.append(dict(r, auto=r["auto"] if active else r["before"]))
        ablations[k] = compact(cohort, "auto")
    matrix = Counter(r["label"] + r["other"] for r in rows)
    n = len(rows)
    exact = sum(matrix[x + x] for x in LABELS)
    expected = sum(
        sum(matrix[a + x] for x in LABELS) * sum(matrix[x + a] for x in LABELS) for a in LABELS
    )
    calls = {k: sum(r[k] for r in rows) for k in ("calls_auto", "calls_old")}
    local = [r for r in rows if r["model"] == "small"]
    actions = Counter()
    for r in rows:
        actions[r["mode"] + "_" + r["label"]] += 1
    return {
        "main": primary,
        "gate": gate(primary["before"], primary["auto"]),
        "by_group": groups,
        "readers": reads,
        "actions": dict(actions),
        "ablations": ablations,
        "agreement": {
            "same": exact,
            "n": n,
            "matrix": dict(matrix),
            "kappa": round((n * exact - expected) / (n * n - expected), 4)
            if expected != n * n
            else None,
        },
        "improvement_pp": interval(rows, rows, "auto", "before"),
        "local": {
            k: dict(Counter(r["label"] for r in local if r[k])) for k in ("old_local", "new_local")
        },
        "inferences": calls,
        "checks": {
            k: dict(
                Counter(r["label"] for r in rows if r["evidence"] == k and r["mode"] == "withhold")
            )
            for k in sorted(TOOLS)
        },
        "reached": dict(Counter(k for r in rows for k in r["tried"])),
    }
