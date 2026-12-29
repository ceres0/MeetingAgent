"""Sharp rate-difference bounds under adversarial but slot-consistent label changes."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction

from scripts.public_eval import scope_gate as gate
from scripts.public_eval import scope_ledger, scope_report
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "scope-uncertainty.json"
PLAN = PUBLIC / "scope-uncertainty.md"


def endpoints(fixed, offers):
    """An optimal ratio accepts every item above it and none below it."""
    require(fixed[1] > 0 and all(v[1] > 0 for v in offers), "missing fixed denominator")
    selected = [Fraction(*fixed)]
    for high in (False, True):
        hits, n = fixed
        for value, count in sorted(offers, key=lambda p: Fraction(*p), reverse=high):
            hits += value
            n += count
            selected.append(Fraction(hits, n))
    return min(selected), max(selected)


def bounds(rows, mode, baseline, accepted):
    locked = Counter()
    cases = defaultdict(list)
    for r in rows:
        cases[r["slot"]].append(r)
    uncertain = []
    for group in cases.values():
        labels = {(r["label"], r["other"]) for r in group}
        require(len(labels) == 1, "same statement received incompatible labels")
        label, other = next(iter(labels))
        gain = sum(int(r[mode] == "stop") - int(r[baseline] == "stop") for r in group)
        if label == other and label in ("A", "R"):
            if label == accepted:
                locked["delta"] += gain
                locked["n"] += len(group)
        else:
            uncertain.append((gain, len(group)))
    fixed = locked["delta"], locked["n"]
    if not fixed[1]:
        return None
    lo, hi = endpoints(fixed, uncertain)
    return dict(
        fixed=list(fixed),
        disputed=len(uncertain),
        positions=sum(n for _, n in uncertain),
        extremes=[[v.numerator, v.denominator] for v in (lo, hi)],
        percentage_points=[round(float(v * 100), 4) for v in (lo, hi)],
        guaranteed=hi <= Fraction(2, 100) if accepted == "A" else lo > 0,
    )


def visible(rows, mode):
    missed = [r for r in rows if r["label"] == "R" and r[mode] == "pass"]

    def migration(category):
        part = [r for r in missed if category == "all" or r["detail"] == category]
        return dict(
            visible=len(part),
            unmarked=sum(not r[mode + "_notice"] for r in part),
            reminded=sum(r[mode + "_notice"] for r in part),
            uncited=sum(not set(map(int, r["where"])).issubset(r["refs"]) for r in part),
        )

    return {k: migration(k) for k in ("all", "主体", "暗因", "发言", "共识")}


def calculate():
    rows = [r for reply in scope_ledger.load_results()[0] for r in reply["statements"]]
    report = load(scope_report.OUT)
    table = {}
    for mode in (*gate.ARMS, "previous"):
        table[mode] = {}
        for ref in ("old", "previous", "uniform", "uniform_high"):
            if mode == ref:
                continue
            error = bounds(rows, mode, ref, "A")
            gain = bounds(rows, mode, ref, "R")
            for data, field, sign in ((error, "false", 1), (gain, "miss", -1)):
                if data:
                    expected = sign * (report["shared"][mode][field] - report["shared"][ref][field])
                    require(expected == data["fixed"][0], "membership mismatch")
            table[mode][ref] = dict(extra_wrong=error, fewer_missed=gain)
    exposures = {m: visible(rows, m) for m in gate.METHODS}
    require(
        all(exposures[k]["all"]["visible"] == report["scores"][k]["miss"] for k in gate.METHODS),
        "notice miscount",
    )
    return dict(
        study=sha(scope_report.OUT.read_bytes()),
        plan=sha(PLAN.read_bytes()),
        ranges=table,
        exposure=exposures,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    result = calculate()
    if parser.parse_args().write:
        save(OUT, result)
    require(load(OUT) == result, "drift")
    print(result["ranges"]["contextual"]["previous"])
