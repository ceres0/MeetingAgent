"""Apply only the preregistered operating points, after decoding the development splits."""

import argparse
import json
import statistics
from collections import Counter

from scripts.public_eval.blind_read import packet
from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.support_model import WEIGHTS

CUTS = (0.50, 0.20, 0.10, 0.05, 0.01, 0.001)
DEVELOP = ("pilot", "transfer")
CHOICE = PUBLIC / "support-choice.json"


def votes(stage, size):
    original, rows = packet(stage)
    data = load(WORK / f"{stage}-support-{size}.json")
    if original != data["input"] or data["revision"] != WEIGHTS[size][0]:
        raise ValueError("unmatched classifier or generation")
    expected = {k + name for k, _, pair in rows for name, state, _ in pair if state == "ok"}
    if expected != set(data["scores"]):
        raise ValueError("missing answers")
    return data["scores"]


def rejections(stage, scores, cut):
    base = load(WORK / f"{stage}-results-candidate.json")
    c = Counter(A=0, R=0, U=0)
    for row in base:
        if row.get("rules") != "pass" or row["exact"]:
            continue
        k = row["key"] + row["model"]
        if scores[k][0] < cut:
            c[row["label"]] += 1
        c["eligible"] += 1
    return dict(c)


def select(grid):
    options = []
    for row in grid:
        total = {k: sum(row[g][k] for g in DEVELOP) for k in "ARU"}
        gain = total["R"] - total["A"]
        if total["A"] > 2 or total["U"] > 6 or gain <= 0:
            continue
        options.append((gain, -total["A"], -total["U"], row["size"] == "small", -row["cut"]))
    if not options:
        return {"size": "small", "cut": 0.05, "diagnosis_only": True}
    *_, small, cut = max(options)
    return {"size": "small" if small else "base", "cut": -cut, "diagnosis_only": False}


def build():
    grid = []
    elapsed = {}
    for size in WEIGHTS:
        evidence = {stage: votes(stage, size) for stage in DEVELOP}
        elapsed[size] = {
            k: round(statistics.median(t for _, t in v.values()), 2) for k, v in evidence.items()
        }
        for cut in CUTS:
            grid.append(
                {
                    "size": size,
                    "cut": cut,
                    **{k: rejections(k, s, cut) for k, s in evidence.items()},
                }
            )
    return {"options": grid, "selected": select(grid), "median_ms": elapsed}


def verify(data):
    registered = load(PUBLIC / "blind-evaluation.json")
    assert data["selected"] == select(data["options"])
    assert [(r["size"], r["cut"]) for r in data["options"]] == [
        (k, c) for k in WEIGHTS for c in CUTS
    ]
    for size in WEIGHTS:
        for stage in DEVELOP:
            source = registered[stage]["versions"]["candidate"]["rules"]
            vals = [r[stage] for r in data["options"] if r["size"] == size]
            for x in vals:
                assert x["R"] <= source["miss"] and x["A"] <= source["accepted_supported"]
                assert x["U"] <= source["U"] - source["U_blocked"]
                assert x["eligible"] == source["miss"] + source["substantive"] - source[
                    "substantive_false_stop"
                ] + source["U"] - source["U_blocked"] - source.get("U_copy", 0)
            for k in "ARU":
                assert all(a[k] >= b[k] >= 0 for a, b in zip(vals[:-1], vals[1:], strict=True))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = build() if args.write else load(CHOICE)
    verify(data)
    if args.write:
        if CHOICE.exists() and data != load(CHOICE):
            raise ValueError("preserve the original decision")
        CHOICE.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(data["selected"])
