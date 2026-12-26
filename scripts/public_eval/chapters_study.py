"""One-to-one, source-coordinate evaluation of chapter starts. Do not use label counts as priors."""

import argparse
import json
from collections import Counter

from meeting_agent.studio import chapters
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, fingerprint
from scripts.public_eval.sources import records


def matched(predicted, expected, radius):
    i = j = n = 0
    while i < len(predicted) and j < len(expected):
        if predicted[i] < expected[j] - radius:
            i += 1
        elif predicted[i] > expected[j] + radius:
            j += 1
        else:
            n += 1
            i += 1
            j += 1
    return n


def metric(row):
    p, r = row["predicted"], row["reference"]

    def rates(tp):
        return {
            "tp": tp,
            "precision": round(tp / max(1, p), 5),
            "recall": round(tp / max(1, r), 5),
            "f1": round(2 * tp / max(1, p + r), 5),
        }

    return {
        "predicted": p,
        "reference": r,
        "exact": rates(row["exact"]),
        "within_one": rates(row["near"]),
    }


def compare(split, tune):
    totals = {}
    n = 0
    for record in records("vcsum", split):
        n += 1
        doc, mapping = build(record)
        turns = doc["turns"]
        pos = chapters.offsets(turns)
        signals = chapters.features(turns, pos, True)
        options = {}
        for size in [1800, 2100, 2400, 2700, 3000] if tune else [2400]:
            count = min(24, len(turns), max(1, round(pos[-1] / size)))
            for mode in ["uniform", "lexical", "cues", "combined"]:
                options[mode + "_" + str(size)] = chapters.locate(pos, signals, count, mode)
        options["deployed"] = chapters.splits(turns)
        target = sorted(q.spans[0][0] for q in record.queries if q.spans[0][0] > 0)
        for key, pred in options.items():
            assert sorted(set(pred)) == pred
            source = [mapping[turns[i]["id"]] for i in pred]
            totals.setdefault(key, Counter()).update(
                predicted=len(source),
                reference=len(target),
                exact=matched(source, target, 0),
                near=matched(source, target, 1),
            )
    return {
        "meetings": n,
        "split": split,
        "code": fingerprint(),
        "boundaries": {k: metric(v) for k, v in totals.items()},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=["train", "dev", "test"], required=True)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    p.add_argument("--tune", action="store_true")
    args = p.parse_args()
    if args.tune and args.split != "train":
        p.error("tune on training only")
    if not args.run.isalnum() or (args.split == "test" and args.frozen != fingerprint()):
        p.error("freeze candidate before test")
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    result = compare(args.split, args.tune)
    with (out / f"chapters-{args.split}.json").open("x") as f:
        json.dump(result, f, indent=2)
    for k, v in result["boundaries"].items():
        print(k, v["predicted"], v["exact"]["f1"], v["within_one"]["f1"])
