"""Validate aggregate spelling trials and real product round trips, no audio or transcript text."""

import argparse
import json
from collections import Counter

from scripts.public_eval.collect import sha
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.term_trials import MODES, TRIALS

RESULT = PUBLIC / "term-results.json"
META = ("speech-long", "recording-questions", "speech-files")
SPLITS = ("dev", "test")


def manifest():
    return {k: sha(PUBLIC / f"{k}.json") for k in META}


def gather():
    data = {"sources": manifest()}
    for split in SPLITS:
        data[split] = {}
        for mode in MODES:
            source = f"{split}-{mode}.json"
            row = json.loads((TRIALS / source).read_text("utf-8"))
            reviewed = json.loads((TRIALS / ("review-" + source)).read_text("utf-8"))
            if reviewed["input"] != row["input"]:
                raise ValueError("changed transcript")
            for group in [*row["variants"].values(), reviewed["counts"]]:
                for key in ("correct", "consistent", "unsure"):
                    group.setdefault(key, 0)
            data[split][mode] = {**row, "review": reviewed["counts"]}
    return data


def require(cond):
    if not cond:
        raise ValueError("unexpected spelling measurement")


def check(data):
    trials = json.loads((PUBLIC / "recording-qa.json").read_text("utf-8"))
    require(data["sources"] == manifest())
    result = Counter()
    for split in SPLITS:
        for mode, decoder in MODES.items():
            d = data[split][mode]
            c = d["counts"]
            expected = 9 if mode != "zh" else 3 if split == "dev" else 2
            require(c["files"] == expected and c["units"] >= c["aligned"] > 0)
            if mode != "zh":
                require(trials[split]["modes"][decoder]["turns"] == d["review"]["exported"])
            groups = d["variants"]
            require(set(groups) == {"literal", "unit", "nearby"})
            for v in groups.values():
                require(v["places"] == v["correct"] + v["consistent"] + v["unsure"])
                require(v["all_agree"] <= v["has_repeat"] <= v["recurring"] <= c["seeds"])
                require(v["has_valid_use"] <= v["recurring"])
            for k in ("places", "correct", "consistent", "unsure"):
                require(0 <= groups["nearby"][k] <= groups["unit"][k] <= groups["literal"][k])
            r = d["review"]
            require(r["seeds"] == c["seeds"])
            require(r["files"] == r["verified"] == expected and r["multi"] <= r["files"])
            require(r["files"] + r["multi"] <= r["changed"] <= 50 * r["files"])
            require(
                r["exported"] >= r["changed"]
                and r["places"] == sum(r[k] for k in ("correct", "consistent", "unsure"))
            )
            require(0 <= r["consistent"] <= groups["literal"]["consistent"])
            result.update(r)
    require(result["verified"] == 41)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = gather() if args.write else json.loads(RESULT.read_text("utf-8"))
    summary = check(data)
    if args.write:
        RESULT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("matched word counts, selected spots and unchanged original turns", dict(summary))


if __name__ == "__main__":
    main()
