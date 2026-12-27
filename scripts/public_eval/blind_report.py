"""Publish paired decisions, not meeting text. Bootstrap two model outputs as one unit."""

import argparse
import json
import random
import statistics
from collections import Counter, defaultdict

from scripts.public_eval.blind_read import STAGES, labeled
from scripts.public_eval.blind_sample import BATCHES, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load

REPORT = PUBLIC / "blind-evaluation.json"
METHODS = ("rules", "int8", "full")
DRAWS = 4000


def paired(raw, old, method, previous=None):
    previous = previous or method
    c = Counter()
    for x, y in zip(raw, old, strict=True):
        label = x["label"]
        c[label] += 1
        if any(x[k] != y[k] for k in ("key", "label", "model", "side", "status", "exact")):
            raise ValueError("unpaired generations")
        if label == "X":
            c["no_" + x["status"]] += 1
            continue
        blocked = x[method] != "pass"
        before = y[previous] != "pass"
        c[label + "_blocked"] += blocked
        c[label + "_new"] += blocked and not before
        c[label + "_released"] += before and not blocked
        if x["exact"]:
            c[label + "_copy"] += 1
            c[label + "_copy_blocked"] += blocked
        if blocked:
            c["reason_" + x[method]] += 1
    c["miss"] = c["R"] - c["R_blocked"]
    c["false_stop"] = c["A_blocked"]
    c["substantive"] = c["A"] - c["A_copy"]
    c["substantive_false_stop"] = c["A_blocked"] - c["A_copy_blocked"]
    c["accepted_supported"] = c["A"] - c["false_stop"]
    c["equal_cost"] = c["miss"] + c["false_stop"]
    c["risk_cost3"] = 3 * c["miss"] + c["false_stop"]
    c["risk_cost5"] = 5 * c["miss"] + c["false_stop"]
    return dict(c)


def interval(a, b, arm, ref="rules"):
    groups = defaultdict(lambda: [0, 0, 0, 0])
    for x, y in zip(a, b, strict=True):
        if x["label"] not in {"A", "R"}:
            continue
        target = 0 if x["label"] == "R" else 2
        bucket = groups[x["key"]]
        bucket[target] += 1
        direction = 1 if target == 0 else -1
        bucket[target + 1] += direction * (int(x[arm] != "pass") - int(y[ref] != "pass"))
    # Include documents with two undecidable outputs in the resampling frame.
    for row in a:
        groups[row["key"]][0] += 0
    table = list(groups.values())
    rng = random.Random(129201)
    populations = [[], []]
    for _ in range(DRAWS):
        draw = rng.choices(table, k=len(table))
        for i, offset in enumerate([0, 2]):
            total = sum(v[offset] for v in draw)
            if total:
                populations[i].append(100 * sum(v[offset + 1] for v in draw) / total)
    out = {"clusters": len(groups)}
    for label, sample in zip(
        ["miss_reduction_pp", "false_stop_reduction_pp"], populations, strict=True
    ):
        sample.sort()
        out[label] = (
            [round(sample[len(sample) // 40], 2), round(sample[39 * len(sample) // 40], 2)]
            if sample
            else None
        )
        out[label + "_draws"] = len(sample)
    return out


def score(stage, tags):
    base = load(WORK / f"{stage}-results-baseline.json")
    fresh = list(labeled(stage))
    if len(base) != len(fresh):
        raise ValueError("reading count changed")
    for (idx, side, key, s, name, status, t, label), row in zip(fresh, base, strict=True):
        if [idx, side, key, name, status, label, bool(t) and norm(t) == norm(s)] != [
            row[k] for k in ("index", "side", "key", "model", "status", "label", "exact")
        ]:
            raise ValueError("labels or source identities changed")
    entries = {}
    for tag in tags:
        actual = load(WORK / f"{stage}-results-{tag}.json")
        entries[tag] = {mode: paired(actual, base, mode) for mode in METHODS}
        if tag in {"baseline", "first", "second", "final", "candidate"}:
            for key in (
                ("small", "large", "business")
                if stage == "business"
                else ("small", "large", "community", "council")
            ):

                def wanted(row, key=key):
                    if key == "business":
                        return row["domain"] == "business"
                    return (
                        row["model"] == key
                        if key in {"small", "large"}
                        else (row["domain"] == "council") == (key == "council")
                    )

                entries[tag][key] = paired(
                    list(filter(wanted, actual)), list(filter(wanted, base)), "rules"
                )
    return entries


def timing(stage):
    out = {}
    for name in ("small", "large"):
        stats = load(WORK / f"{stage}-{name}.json")
        out[name] = {
            "n": len(stats),
            "median_ms": round(statistics.median(r["ms"] for r in stats), 2),
            "outputs": sum(r["out"] for r in stats),
        }
    for mode in ("int8", "full"):
        rows = load(WORK / f"{stage}-{mode}.json")["rows"]
        out[mode] = {
            "n": len(rows),
            "median_ms": round(statistics.median(t for _, t in rows.values()), 2),
        }
    return out


def critic():
    output = {}
    for name in ("small", "large"):
        probe = load(WORK / f"pilot-critic-{name}.json")
        if probe["generations"] != load(PUBLIC / "blind-pilot-review.json")["generations"]:
            raise ValueError("critic input drift")
        c = Counter()
        for _, _, k, _src, generator, status, _t, label in labeled("pilot"):
            if status != "ok":
                continue
            ((a, b), _) = probe["rows"][k + generator]
            c.update(
                total=1,
                both_yes=a > 0 and b > 0,
                support_yes=a > 0,
                change_yes=b > 0,
                consistent_risk=a < 0 and b > 0,
                correct_risk=label == "R" and a < 0 and b > 0,
            )
        c["median_ms"] = round(statistics.median(t for _, t in probe["rows"].values()), 1)
        output[name] = dict(c)
    return output


def write(stage, tags):
    info = score(stage, tags)
    data = load(REPORT) if REPORT.exists() else {}
    current = data.setdefault(stage, {"versions": {}, "timing": timing(stage)})
    current["versions"].update(info)
    baseline = load(WORK / f"{stage}-results-baseline.json")
    for tag in tags:
        rows = load(WORK / f"{stage}-results-{tag}.json")
        if tag != "baseline":
            current.setdefault("intervals", {})[tag] = interval(rows, baseline, "rules")
    if stage == "pilot":
        current["critic"] = critic()
    check(data, False)
    REPORT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def check(data, complete=True):
    if complete:
        assert set(data) == set(STAGES)
    inventory = load(PUBLIC / "blind-sample.json")
    manifest = load(PUBLIC / "blind-sources.json")
    assert len({row[0] for row in manifest["bulletins"]}) == len(manifest["bulletins"]) == 104
    assert sum(v["n"] for v in inventory["batches"].values()) == 145
    assert len({v["input"] for v in inventory["batches"].values()}) == 3
    for stage, record in data.items():
        if stage == "business":
            ir = load(PUBLIC / "blind-business-files.json")
            assert len(ir["files"]) == 59 and sum(ir["counts"].values()) == 118
            n = ir["n"]
            assert n == ir["counts"]["selected"] == 27
        else:
            n = inventory["batches"][stage]["n"]
            assert n <= BATCHES[stage] * 2
        labels = load(PUBLIC / f"blind-{stage}-review.json")["labels"]
        assert len(labels) == n and all(len(x) == 2 and set(x) <= set("ARUX") for x in labels)
        counts = Counter("".join(labels))
        for stats in record["versions"].values():
            for name, c in stats.items():
                assert all(type(n) is int and n >= 0 for n in c.values())
                assert c["miss"] + c.get("R_blocked", 0) == c.get("R", 0)
                assert c["false_stop"] + c["accepted_supported"] == c.get("A", 0)
                assert c["substantive_false_stop"] <= c["substantive"] <= c.get("A", 0)
                assert c["equal_cost"] == c["miss"] + c["false_stop"]
                if name in METHODS:
                    assert all(c.get(k, 0) == counts[k] for k in "ARUX")
                ref = record["versions"]["baseline"][name]
                assert ref["miss"] - c["miss"] == c.get("R_new", 0) - c.get("R_released", 0)
                assert c["false_stop"] - ref["false_stop"] == c.get("A_new", 0) - c.get(
                    "A_released", 0
                )
            for family in [
                ("small", "large"),
                ("business",) if stage == "business" else ("community", "council"),
            ]:
                for k in ("A", "R", "U", "X", "miss", "false_stop"):
                    assert sum(stats[t].get(k, 0) for t in family) == stats["rules"].get(k, 0)
        for entry in record.get("intervals", {}).values():
            assert entry["clusters"] == n
    return True


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", choices=STAGES)
    p.add_argument(
        "--tags", nargs="+", choices=["baseline", "first", "second", "final", "candidate"]
    )
    args = p.parse_args()
    if args.write:
        write(args.write, args.tags or ["baseline", "final"])
    else:
        check(load(REPORT))
    print("Paired decisions and grouped totals verified.")
