"""Leave one complete meeting series out. Secondary diagnostic, never promotion data."""

import argparse
from collections import Counter, defaultdict
from math import comb

from scripts.public_eval import balance_gate as gate
from scripts.public_eval import balance_ledger, balance_report
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "balance-stability.md"
OUT = PUBLIC / "balance-leave-one.json"
FIXED = ("balanced", "strict", "uniform", "uniform_high", "new_strict")
FAMILY = len(gate.ARMS) * len(FIXED)


def two_sided(wins, losses):
    n = wins + losses
    # Exact symmetric binomial on groups with a nonzero change.
    return min(1.0, 2 * sum(comb(n, j) for j in range(min(wins, losses) + 1)) / (1 << n))


def passes(total):
    return dict(
        less_missed=total["miss"] > 0,
        less_error=total["errors"] > 0,
        fewer_focus=total["focus"] > 0,
        budget=total["A"] > 0 and total["wrong"] * 100 <= 2 * total["A"],
    )


def series(replies, mode, reference):
    by_id = defaultdict(Counter)
    for q in replies:
        s = by_id[q["record"]["cluster"]]
        s["requests"] += 1
        for r in q["statements"]:
            change = int(r[mode] == "stop") - int(r[reference] == "stop")
            if r["label"] == "A":
                s["A"] += 1
                s["wrong"] += change
                s["errors"] -= change
            elif r["label"] == "R":
                s["R"] += 1
                s["miss"] += change
                s["errors"] += change
                if r["detail"] in ("主体", "暗因"):
                    s["target"] += 1
                    s["focus"] += change
    total = Counter()
    for c in by_id.values():
        total.update(c)
    require(total["R"] > 0 and total["A"] > 0, "need both labels")
    indicators = []
    missing = []
    wrong = []
    focus = []
    failed = []
    for key, values in by_id.items():
        left = total.copy()
        left.subtract(values)
        require(left["A"] and left["R"], "undefined after removal")
        flags = passes(left)
        indicators.append(flags)
        if not all(flags.values()):
            failed.append(key)
        missing.append(left["miss"] * 100 / left["R"])
        wrong.append(left["wrong"] * 100 / left["A"])
        focus.append(left["focus"])
    gains = sum(z["errors"] > 0 for z in by_id.values())
    losses = sum(z["errors"] < 0 for z in by_id.values())
    p = two_sided(gains, losses)

    def limits(vals):
        return [round(min(vals), 4), round(max(vals), 4)]

    return dict(
        groups=len(by_id),
        largest_requests=max(s["requests"] for s in by_id.values()),
        complete=passes(total),
        overall={k: total[k] for k in ("miss", "wrong", "focus", "errors", "A", "R", "target")},
        kept={k: sum(v[k] for v in indicators) for k in indicators[0]},
        together=len(by_id) - len(failed),
        exceptions=sorted(failed),
        fewer_missed_pp=limits(missing),
        more_wrong_pp=limits(wrong),
        focus_gain=limits(focus),
        wins=gains,
        losses=losses,
        ties=len(by_id) - gains - losses,
        sign_p=round(p, 8),
        bonferroni_p=round(min(1.0, FAMILY * p), 8) if reference in FIXED else None,
    )


def compute():
    replies, *_ = balance_ledger.load_results()
    record = load(balance_report.OUT)
    table = {}
    for mode in gate.ARMS:
        table[mode] = {}
        for ref in (*gate.BASES, *FIXED):
            info = series(replies, mode, ref)
            v = record["scores"][mode]
            base = record["scores"][ref]
            require(
                info["overall"]["miss"] == base["miss"] - v["miss"]
                and info["overall"]["wrong"] == v["false"] - base["false"]
                and info["overall"]["errors"] == base["errors"] - v["errors"]
                and info["groups"] == 145,
                "series or action mismatch",
            )
            table[mode][ref] = info
    return dict(
        plan=sha(PLAN.read_bytes()),
        study=sha(balance_report.OUT.read_bytes()),
        family=FAMILY,
        table=table,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    data = compute()
    if args.write:
        save(OUT, data)
    require(load(OUT) == data, "changed sensitivity")
    print(
        "verified",
        data["family"],
        "fixed comparisons",
        data["table"]["adaptive"]["previous"]["together"],
    )
