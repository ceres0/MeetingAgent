"""Keep the fourth-round failure and subsequent replay separate from new evidence."""

import argparse
import json
import statistics
from collections import Counter

from scripts.public_eval.blind_read import labeled
from scripts.public_eval.blind_report import interval, paired
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.support_calibrate import votes

OUTPUT = PUBLIC / "retest-evaluation.json"
STEPS = ("history", "prior", "scope", "final")
GROUPS = ("committee", "issuer", "small", "large")


def reading(stage, revision):
    dest = WORK / f"{stage}-read-{revision}.json"
    input_by_model = {
        v["key"] + m: v["text"]
        for m in ("small", "large")
        for v in load(WORK / f"{stage}-{m}.json")
    }
    domains = {k: group for k, group, *_ in load(WORK / f"{stage}.json")}
    rows = []
    for _, side, key, src, name, status, text, label in labeled(stage):
        issue, caution = replay(src, input_by_model[key + name], compact=revision != "history")
        rows.append(
            dict(
                key=key,
                side=side,
                domain=domains[key],
                model=name,
                status=status,
                label=label,
                exact=bool(text) and norm(src) == norm(text),
                short=bool(norm(text)) and len(norm(text)) * 10 <= 9 * len(norm(src)),
                rules=issue,
                caution=caution,
            )
        )
    if dest.exists() and load(dest) != rows:
        raise ValueError("do not overwrite an earlier result")
    dest.write_text(json.dumps(rows))
    print(stage, revision, Counter((v["label"], v["rules"] != "pass") for v in rows))


def values(stage, name):
    return load(WORK / f"{stage}-read-{name}.json")


def summary(current, baseline):
    result = paired(current, baseline, "rules")
    passed = [x for x in current if x["rules"] == "pass" and x["label"] != "X"]
    result["usable"] = sum(x["label"] == "A" and x["short"] for x in passed)
    for name in "ARU":
        result["warning_" + name] = sum(x["label"] == name and x["caution"] for x in passed)
    return result


def compare(stage):
    versions = STEPS if stage == "support" else ("history", "prior", "final")
    runs = {name: values(stage, name) for name in versions}
    fresh = list(labeled(stage))
    for (_, side, key, _, model, status, _, label), row in zip(
        fresh, runs["final"], strict=True
    ):
        if (side, key, model, status, label) != (
            row["side"],
            row["key"],
            row["model"],
            row["status"],
            row["label"],
        ):
            raise ValueError("unmatched model judgement")
    result = {}
    for scope in ("all", *GROUPS):
        groups = {
            k: [x for x in v if scope in ("all", x["domain"], x["model"])] for k, v in runs.items()
        }
        result[scope] = {name: summary(rows, groups["prior"]) for name, rows in groups.items()}
    result["intervals"] = {
        name: interval(runs["final"], runs[name], "rules") for name in ("history", "prior")
    }
    joint = votes(stage, "base")
    timing = []
    flags = Counter(A=0, R=0, U=0)
    for x in runs["final"]:
        if x["label"] == "X" or x["rules"] != "pass" or x["exact"] or x["caution"]:
            continue
        prob, t = joint[x["key"] + x["model"]]
        if prob < 0.5:
            flags[x["label"]] += 1
        timing.append(t)
    result["optional"] = {
        "examined": len(timing),
        "low": dict(flags),
        "median_ms": round(statistics.median(timing), 2),
    }
    return result


def verify(data):
    assert set(data) == {"support", "retest"}
    prior = load(PUBLIC / "support-evaluation.json")
    for stage, result in data.items():
        labels = load(PUBLIC / f"blind-{stage}-review.json")
        inputs = load(PUBLIC / f"{stage}-sample.json")
        n = inputs["n"]
        assert len(labels["labels"]) == n and set("".join(labels["labels"])) <= set("ARUX")
        assert n == sum(d["accepted"] for d in inputs["domains"].values())
        for k in ("committee", "issuer"):
            counts = inputs["domains"][k]
            assert counts["accepted"] <= 48
            assert counts["candidates"] * 2 + counts.get("cue", 0) == sum(counts.values())
            assert counts["candidates"] == len(load(PUBLIC / f"{stage}-{k}.json"))
        assert all(v["clusters"] == n for v in result["intervals"].values())
        assert set(result["all"]) == (set(STEPS) if stage == "support" else set(STEPS) - {"scope"})
        for k in ("all", *GROUPS):
            ref = result[k]["prior"]
            for method, row in result[k].items():
                assert row["miss"] == row["R"] - row["R_blocked"]
                assert row["false_stop"] + row["accepted_supported"] == row["A"]
                assert row["usable"] <= row["accepted_supported"]
                assert row["miss"] == ref["miss"] - row["R_new"] + row["R_released"]
                assert row["false_stop"] == ref["false_stop"] + row["A_new"] - row["A_released"]
                assert (
                    row["warning_R"] <= row["miss"]
                    and row["warning_A"] <= row["accepted_supported"]
                )
                assert row["equal_cost"] == row["miss"] + row["false_stop"]
                if k == "all":
                    for field in "ARUX":
                        assert row.get(field, 0) == "".join(labels["labels"]).count(field)
                    for field in (
                        "miss",
                        "false_stop",
                        "usable",
                        "R",
                        "A",
                        "warning_R",
                        "warning_A",
                        "equal_cost",
                    ):
                        for family in (GROUPS[:2], GROUPS[2:]):
                            assert row[field] == sum(result[g][method][field] for g in family)
                if stage == "support" and method in ("history", "prior"):
                    old = prior[k]["rules" if method == "prior" else "history"]
                    assert all(
                        row[x] == old[x] for x in ("miss", "false_stop", "usable", "equal_cost")
                    )
        flags = result["optional"]
        final = result["all"]["final"]
        assert sum(flags["low"].values()) <= flags["examined"] <= 2 * n
        assert flags["low"]["R"] <= final["miss"] - final["warning_R"]
        assert flags["low"]["A"] <= final["accepted_supported"] - final["warning_A"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", choices=STEPS)
    p.add_argument("--stage", choices=["support", "retest"])
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    if a.replay:
        if not a.stage or (a.stage == "retest" and a.replay == "scope"):
            p.error("select a valid evaluation stage for this replay")
        reading(a.stage, a.replay)
    else:
        result = {s: compare(s) for s in ("support", "retest")} if a.write else load(OUTPUT)
        verify(result)
        if a.write:
            OUTPUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print("Verified the subsequent repair and independent holdout.")
