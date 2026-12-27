"""Separate held-out, supplementary and development replays. Only aggregate flags are written."""

import argparse
import json
from collections import Counter

from scripts.public_eval.blind_read import STAGES, labeled
from scripts.public_eval.blind_report import interval, paired
from scripts.public_eval.blind_scope import is_content
from scripts.public_eval.blind_sources import PUBLIC, WORK, load

OUT = PUBLIC / "blind-summary.json"
GROUPS = {"development": ["pilot", "transfer"], "holdout": ["sealed", "business"]}


def check_taxonomy(trials, *, raw=False):
    errors = load(PUBLIC / "blind-issues.json")
    for stage in GROUPS["holdout"]:
        tags = trials[stage]["versions"]
        assert {"baseline", "first", "candidate", "final"} <= set(tags)
        result = tags["final"]["rules"]
        labels = load(PUBLIC / f"blind-{stage}-review.json")["labels"]
        seen = set()
        for metric, expected in [("miss", "R"), ("false_stop", "A")]:
            counts = errors[stage][metric]
            assert sum(map(len, counts.values())) == result[metric]
            for category, group in counts.items():
                for index, side in group:
                    assert 1 <= index <= len(labels) and side in {0, 1}
                    assert labels[index - 1][side] == expected
                    assert (index, side) not in seen
                    seen.add((index, side))
                    if raw:
                        rows = load(WORK / f"{stage}-results-final.json")
                        row = rows[(index - 1) * 2 + side]
                        assert (row["index"], row["side"]) == (index, side)
                        assert row["rules"] == ("pass" if metric == "miss" else category)


def compare(groups):
    data = {}
    for stage in groups:
        material = {k: is_content(s) for _, _, k, s, *_ in labeled(stage)}

        def rows(version, stage=stage):
            return load(WORK / f"{stage}-results-{version}.json")

        before = rows("baseline")
        candidate = rows("candidate")
        current = rows("final") if stage in GROUPS["holdout"] else candidate
        changes = sum(c != f for c, f in zip(candidate, current, strict=True))
        wire = {
            v: load(WORK / f"{stage}-wire-{v}.json") for v in ["baseline", "candidate", "release"]
        }
        data[stage] = {
            "base": before,
            "new": current,
            "changes": changes,
            "wire": wire,
            "material": material,
        }
    base = [x for sample in data.values() for x in sample["base"]]
    new = [x for sample in data.values() for x in sample["new"]]
    locations = {k: m for sample in data.values() for k, m in sample["material"].items()}
    if len(locations) * 2 != len(base):
        raise ValueError("repeated source")
    result = {
        "documents": len(locations),
        "metadata": sum(not v for v in locations.values()),
        "repair_differences": sum(v["changes"] for v in data.values()),
        "wire": {
            k: dict(sum((Counter(d["wire"][k]) for d in data.values()), Counter()))
            for k in ("baseline", "candidate", "release")
        },
    }
    for mode in ["rules", "int8", "full", "content", "small", "large"]:

        def subset(rows, mode=mode):
            if mode == "content":
                return [r for r in rows if locations[r["key"]]]
            if mode in {"small", "large"}:
                return [r for r in rows if r["model"] == mode]
            return rows

        method = mode if mode in {"int8", "full"} else "rules"
        a, b = subset(base), subset(new)
        result[mode] = {"baseline": paired(a, a, method), "release": paired(b, a, method)}
        if mode in {"rules", "int8", "content"}:
            result[mode]["intervals"] = interval(b, a, method, method)
    return result


def verify(data, *, raw=False):
    trials = load(PUBLIC / "blind-evaluation.json")
    check_taxonomy(trials, raw=raw)
    for key, groups in GROUPS.items():
        r = data[key]
        assert r["documents"] == (104 if key == "development" else 68)
        assert r["repair_differences"] == 0
        assert set(groups) <= set(STAGES)
        for counts in r["wire"].values():
            assert counts["rules_replays"] == counts["int8_replays"] == r["documents"] * 2
        for scope in ("rules", "int8", "full", "small", "large", "content"):
            a, b = (r[scope][tag] for tag in ("baseline", "release"))
            assert sum(b.get(x, 0) for x in "ARUX") == 2 * (
                (r["documents"] - r["metadata"])
                if scope == "content"
                else r["documents"] / 2
                if scope in {"small", "large"}
                else r["documents"]
            )
            assert a["miss"] - b["miss"] == b.get("R_new", 0) - b.get("R_released", 0)
            assert b["false_stop"] - a["false_stop"] == b.get("A_new", 0) - b.get("A_released", 0)
            if scope != "content":
                for tag, stats in (("baseline", a), ("candidate", b)):
                    for metric in (
                        "miss",
                        "false_stop",
                        "equal_cost",
                        "substantive",
                        "substantive_false_stop",
                    ):
                        assert (
                            sum(trials[g]["versions"][tag][scope][metric] for g in groups)
                            == stats[metric]
                        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = {key: compare(groups) for key, groups in GROUPS.items()} if args.write else load(OUT)
    verify(data, raw=args.write)
    if args.write:
        OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print("Checked paired masks, wire replays and sensitivity to metadata.")
