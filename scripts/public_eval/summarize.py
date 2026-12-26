"""Publish aggregate-only comparisons after checking every paired record and split.

Percentile intervals resample *groups*, not turns. The original micro-average
definition is preserved by carrying each sampled group's total count with it.
"""

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from scripts.public_eval.bootstrap import history
from scripts.public_eval.collect import HOME
from scripts.public_eval.sources import ALL, digest, lines

SEED = 12262026
DRAWS = 2000


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        f.write("\n")


def changes(groups):
    if not groups or not all(groups.values()):
        raise ValueError("empty stratum")
    pairs = [v for row in groups.values() for v in row]
    aggregated = [(sum(row), len(row)) for row in groups.values()]
    res = {
        "groups": len(groups),
        "n": len(pairs),
        "delta": round(sum(pairs) / len(pairs), 7),
        "improved": sum(v > 0 for v in pairs),
        "worse": sum(v < 0 for v in pairs),
        "tied": sum(v == 0 for v in pairs),
    }
    if len(groups) >= 3:
        rng = random.Random(SEED)
        values = []
        for _ in range(DRAWS):
            sample = rng.choices(aggregated, k=len(aggregated))
            values.append(sum(x for x, _ in sample) / sum(n for _, n in sample))
        values.sort()
        res["percentile_95"] = [
            round(values[i], 7) for i in (int(0.025 * DRAWS), int(0.975 * DRAWS) - 1)
        ]
    return res


def compare(a, b):
    if len(a) != len(b):
        raise ValueError("different record count")
    by_key = defaultdict(lambda: defaultdict(list))
    seen = set()
    for before, after in zip(a, b, strict=True):
        for key in ("id", "sha", "group", "queries", "chars", "turns"):
            if before[key] != after[key]:
                raise ValueError(f"unpaired input field {key}")
        if before["id"] in seen:
            raise ValueError("duplicate record")
        seen.add(before["id"])
        group = after["group"]
        if len(before["qa"]) != before["queries"]:
            raise ValueError("missing question")
        for x, y in zip(before["qa"], after["qa"], strict=True):
            if x["spans"] != y["spans"]:
                raise ValueError("annotation mismatch")
            for field in ("hit1", "hit5", "span5", "rr5", "reference_f1"):
                if x[field] is not None:
                    by_key[field][group].append(y[field] - x[field])
        if "summary_f1" in before:
            by_key["summary_f1"][group].append(after["summary_f1"] - before["summary_f1"])
        if "markers" in before:
            for layer in ("markers", "masked"):
                for event in ("actions", "decisions", "owners"):
                    x = before[layer][event]
                    y = after[layer][event]
                    if x["marked"] != y["marked"]:
                        raise ValueError("label denominator drift")
    return {metric: changes(values) for metric, values in sorted(by_key.items())}


def validated(root, corpus, split, pinned):
    path = root / f"{corpus}-{split}"
    metadata = load(path.with_suffix(".json"))
    rows = list(lines(path.with_suffix(".jsonl")))
    if (metadata["corpus"], metadata["split"], metadata["sample_modulo"]) != (corpus, split, 0):
        raise ValueError("wrong split or subsampling")
    if metadata["manifest"] != digest("".join(row["id"] + row["sha"] for row in rows)):
        raise ValueError("incomplete run")
    if (
        len(rows),
        sum(len(r["qa"]) for r in rows),
        sum(r["chars"] for r in rows),
        sum(r["turns"] for r in rows),
    ) != tuple(pinned[k] for k in ("records", "queries", "characters", "turns")):
        raise ValueError("inventory mismatch: " + corpus + "-" + split)
    if metadata["stats"]["records"] != len(rows):
        raise ValueError("bad report")
    return metadata, rows


def generate(before, after, splits):
    inputs = history()
    revisions = {}
    versions = {}
    out = {"paired_groups": {"seed": SEED, "draws": DRAWS}, "runs": {}, "corpora": {}}
    for corpus in ALL:
        sets = inputs[corpus]["partitions"]
        targets = out["corpora"][corpus] = {}
        for split in splits:
            if split not in sets:
                continue
            a, r = validated(before, corpus, split, sets[split])
            b, s = validated(after, corpus, split, sets[split])
            if a["manifest"] != b["manifest"]:
                raise ValueError("different records")
            for label, meta in [("baseline", a), ("candidate", b)]:
                if (
                    revisions.setdefault(label, meta["code"]) != meta["code"]
                    or versions.setdefault(label, meta["version"]) != meta["version"]
                ):
                    raise ValueError(f"{label} changed during evaluation")
                if meta.get("e5", False) or meta.get("cross", False):
                    raise ValueError("primary report must use the default")
                out["runs"][label] = {
                    "code": meta["code"],
                    "version": meta["version"],
                    "python": meta["python"],
                }
            targets[split] = {
                "manifest": a["manifest"],
                "baseline": a["stats"],
                "candidate": b["stats"],
                "paired": compare(r, s),
            }
    out["intake"] = {}
    out["controls"] = {}
    for split in splits:
        for label, folder in (("baseline", before), ("candidate", after)):
            intake = load(folder / f"intake-{split}.json")
            if intake["code"] != revisions[label] or intake["split"] != split:
                raise ValueError("intake revision mismatch")
            for corpus, row in intake["scores"].items():
                if row["records"] != inputs[corpus]["partitions"][split]["records"]:
                    raise ValueError("raw count mismatch")
            out["intake"].setdefault(split, {})[label] = intake["scores"]
        if split == "train":
            continue
        x, y = [load(folder / f"controls-{split}.json") for folder in (before, after)]
        for k in x:
            if x[k]["selection"] != y[k]["selection"] or x[k]["pairs"] != y[k]["pairs"]:
                raise ValueError("stress test pairing does not match")
        out["controls"][split] = {"baseline": x, "candidate": y}
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", default="baseline")
    p.add_argument("--candidate", default="final")
    p.add_argument(
        "--splits", nargs="+", choices=["train", "dev", "test"], default=["train", "dev", "test"]
    )
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if not all(name.isalnum() for name in (args.baseline, args.candidate)):
        p.error("simple run names only")
    result = generate(HOME / "runs" / args.baseline, HOME / "runs" / args.candidate, args.splits)
    write(args.out, result)
    print("verified paired aggregate", result["runs"])
