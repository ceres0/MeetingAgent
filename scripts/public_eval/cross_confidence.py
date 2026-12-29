"""Post-specified stress tests. These never alter the primary labels or release gate."""

import argparse
from collections import Counter

from scripts.public_eval import cross_report
from scripts.public_eval.blind_report import interval
from scripts.public_eval.cross_assessment import REFERENCE
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.exchange_assessment import agreement_table
from scripts.public_eval.exchange_report import GRADE as OLD
from scripts.public_eval.exchange_report import read as old_rows
from scripts.public_eval.exchange_report import verify as old_sample
from scripts.public_eval.semantic_runner import save

DEST = PUBLIC / "cross-sensitivity.json"


def margin(row, before, after, label):
    # 100 * paired excess false stops - 2 * supported outcomes. Equality
    # passes. Reclassifying a row also changes the denominator.
    if label != "A":
        return 0
    return 100 * (int(row[after] == "stop") - int(row[before] == "stop")) - 2


def tipping(rows, before="base", after="candidate"):
    units = sum(margin(r, before, after, r["label"]) for r in rows)
    possible = []
    uncertain = []
    for r in rows:
        if {r["label"], r["other"]} == {"A", "R"}:
            gain = margin(r, before, after, r["other"]) - margin(r, before, after, r["label"])
            possible.append(gain)
        elif r["label"] == "U":
            uncertain.append(margin(r, before, after, "A"))

    def minimum(gains):
        total = units
        if total > 0:
            return 0
        for i, gain in enumerate(sorted((g for g in gains if g > 0), reverse=True), 1):
            total += gain
            if total > 0:
                return i
        return None

    return {
        "budget_margin": -units,
        "conflicts": len(possible),
        "eligible_adverse": sum(x > 0 for x in possible),
        "over_after": minimum(possible),
        "including_uncertain": minimum(possible + uncertain),
        "uncertain_extra_stops": sum(v > 0 for v in uncertain),
        "paired_conflict_bounds": [
            units + sum(min(0, g) for g in possible),
            units + sum(max(0, g) for g in possible),
        ],
    }


def direction(rows, ref):
    transitions = Counter()
    net = {}
    for row in rows:
        key = row["key"]
        net.setdefault(key, [0, 0])
        change = int(row["candidate"] == "stop") - int(row[ref] == "stop")
        if row["label"] not in ("A", "R"):
            continue
        if change:
            transitions[row["label"] + ("+" if change == 1 else "-")] += 1
        net[key][int(row["label"] == "A")] += change
    return {
        "paired": dict(transitions),
        "groups_lower_miss": sum(x > 0 for x, y in net.values()),
        "groups_higher_miss": sum(x < 0 for x, y in net.values()),
        "groups_more_false": sum(y > 0 for x, y in net.values()),
        "groups_less_false": sum(y < 0 for x, y in net.values()),
        "groups_tied_errors": sum(x == y for x, y in net.values()),
        "groups_lower_errors": sum(x > y for x, y in net.values()),
        "groups_higher_errors": sum(x < y for x, y in net.values()),
    }


def uncertainty(rows, ref):
    # Preserve the original group sampling frame even for sensitivity subsets.
    shared = [r if r["label"] == r["other"] else r | {"label": "U"} for r in rows]
    direct = [r if r["basis"] != "I" else r | {"label": "U"} for r in rows]
    second = [r | {"label": r["other"]} for r in rows]
    return {
        "tipping": tipping(rows, ref),
        "direction": direction(rows, ref),
        "panels": {
            key: {
                "reference": measure(data, ref),
                "candidate": measure(data, "candidate"),
                "bounds": interval(data, data, "candidate", ref),
            }
            for key, data in (
                ("primary", rows),
                ("shared", shared),
                ("secondary", second),
                ("direct", direct),
            )
        },
    }


def report():
    newer = cross_report.read(True)
    earlier = old_rows(old_sample(), True)
    alternate = load(REFERENCE)
    require(
        load(OLD)["generations"] == alternate["generations"]
        and agreement_table("".join(load(OLD)["labels"]), alternate["codes"])
        == alternate["agreement"],
        "rereading drift",
    )
    for r, k in zip(earlier, alternate["codes"], strict=True):
        r["other"] = k[1]
    prior = [r for r in earlier if r["arm"] == "prior"]
    results = {
        "old": uncertainty(prior, "base"),
        "new": {
            k: uncertainty(newer, k)
            for k in ("base", "first", "strict", "balanced", "new_strict", "structure")
        },
    }
    results["ledger"] = sha(cross_report.REPORT.read_bytes())
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    result = report()
    if p.parse_args().write:
        save(DEST, result)
    require(result == load(DEST), "different sensitivity")
    for k, v in result["new"].items():
        print(k, v["tipping"], v["direction"])
