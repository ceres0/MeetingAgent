"""Measure how much reader agreement depends on context, calibration and A/B order."""

import argparse
from collections import Counter
from contextlib import nullcontext

from scripts.public_eval import exchange_wire
from scripts.public_eval.cross_wire import HOME, isolated
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_assessment import agreement_table, category
from scripts.public_eval.exchange_readers import examples
from scripts.public_eval.semantic_runner import save

THRESHOLD = 1.75
CALIBRATE = PUBLIC / "cross-calibration.json"
REFERENCE = PUBLIC / "cross-reread.json"
SECOND = PUBLIC / "cross-secondary.json"


def record(stage, previous=False):
    folder = exchange_wire.HOME if previous else HOME
    raw = load(folder / (stage + "-review/result.json"))
    with isolated() if stage == "cross" else nullcontext(exchange_wire) as mod:
        expected = mod.masked(stage)
    require(
        [k for k, _, _ in raw["rows"]] == [v["key"] for v in expected]
        and len(expected) * 2 == raw["calls"],
        "unpaired second reading",
    )
    values = {k: (p, q) for k, p, q in raw["rows"]}
    with isolated() if stage == "cross" else nullcontext(exchange_wire) as mod:
        hashes, rows = mod.panel(stage)
    pairs = []
    for group, items in rows:
        for _, _, state, refs, t in items:
            pairs.append(
                values[sha(canonical([group[0], sorted(refs), t]))] if state == "ok" else None
            )
    return pairs, {"generations": hashes, "cost": {k: v for k, v in raw.items() if k != "rows"}}


def codes(pairs, cutoff):
    def vote(x):
        return "A" if x > 0 else "R" if x < 0 else "U"

    result = []
    for row in pairs:
        if row is None:
            result.append("XXXX")
            continue
        a, b = row
        val = (a + b) * 0.5
        result.append(vote(val) + ("A" if val >= cutoff else "R") + vote(a) + vote(b))
    return result


def controls():
    truth = examples()
    evidence = load(HOME / "controls-review/result.json")
    require([x["key"] for x in truth] == [v[0] for v in evidence["rows"]], "changed controls")
    by_kind = Counter(
        x["kind"]
        for x, (_, a, b) in zip(truth, evidence["rows"], strict=True)
        if (a + b > 0) == x["correct"]
    )
    require(
        sum(by_kind.values()) >= 64 and len(by_kind) == 5 and min(by_kind.values()) >= 12,
        "control gate",
    )
    return {
        "correct": sum(by_kind.values()),
        "by_kind": dict(by_kind),
        "cost": {k: v for k, v in evidence.items() if k != "rows"},
    }


def calibration():
    tags = "".join(load(exchange_wire.HOME / "dev-readings.json")["labels"])
    runs = {}
    for key, prior in (("with_background", True), ("cited_only", False)):
        values, meta = record("dev", prior)
        sweep = []
        for unit in range(-8, 17):
            cut = unit / 4
            counter = Counter(
                category(t) + v[1]
                for t, v in zip(tags, codes(values, cut), strict=True)
                if t not in "UX"
            )
            score = 0.5 * sum(counter[k + k] / (counter[k + "A"] + counter[k + "R"]) for k in "AR")
            sweep.append([cut, round(score, 6), dict(counter)])
        best = max(sweep, key=lambda row: (row[1], -abs(row[0])))
        require(best[0] == (1.25 if prior else THRESHOLD), "threshold changed")
        runs[key] = meta | {
            "sweep": sweep,
            "chosen": best,
            "agreement": agreement_table(tags, codes(values, best[0])),
        }
    save(CALIBRATE, {"readers": runs, "controls": controls()})
    print("selected", THRESHOLD)


def reviewed(stage):
    result, meta = record(stage)
    receipts = codes(result, THRESHOLD)
    return meta | {"threshold": THRESHOLD, "codes": receipts}


def reread():
    tags = "".join(load(exchange_wire.GRADE)["labels"])
    value = reviewed("test")
    extra = agreement_table(tags, value["codes"])
    require(
        value["generations"] == load(exchange_wire.GRADE)["generations"], "changed historical panel"
    )
    save(REFERENCE, value | {"agreement": extra})
    print(extra)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("dev", "test", "cross"))
    a = p.parse_args()
    if a.stage == "dev":
        calibration()
    elif a.stage == "test":
        reread()
    else:
        from scripts.public_eval.cross_wire import GRADE

        value = reviewed("cross")
        require(value["generations"] == load(GRADE)["generations"], "primary not locked")
        save(SECOND, value)
        print("second", value["cost"])
