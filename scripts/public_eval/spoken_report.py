"""Validate conversation-level results. No dialogue excerpts or voice features."""

import argparse
import json
from collections import Counter

from scripts.public_eval.cue_rerank import FOLDER
from scripts.public_eval.speech_data import sha
from scripts.public_eval.speech_long import LONG, PUBLIC
from scripts.public_eval.spoken import SCORES

DEST = PUBLIC / "spoken-results.json"
KEYS = [
    "zh-all-auto",
    *(f"en-{split}-{mode}" for split in ("dev", "test") for mode in ("manual", "auto", "en_plus")),
]


def load(path):
    return json.loads(path.read_text("utf-8"))


def gather(label):
    result = {
        "audio": sha(LONG),
        "rank": {k: load(FOLDER / (k + ".json")) for k in ("train", "dev", "test", "external")},
    }
    for stage, key in (("before", "original"), ("after", label)):
        entries = result[stage] = {}
        for name in KEYS:
            data = load(SCORES / f"{key}-{name}.json")
            r = Counter()
            for item in data.pop("per_file").values():
                r.update(item)
            if dict(r) != data["counts"]:
                raise ValueError("incorrect reduction")
            entries[name] = data
    return result


def require(cond):
    if not cond:
        raise ValueError("unexpected conversation measurement")


def validate(data):
    require(data["audio"] == sha(LONG))
    for name in KEYS:
        first, second = (data[k][name] for k in ("before", "after"))
        require(first["inputs"] == second["inputs"])
        pre, c = first["counts"], second["counts"]
        for key in ("turns", "files", "acts", "marked", "all_hit", "all_time", "with_review_count"):
            require(pre[key] == c[key])
        if name.startswith("zh"):
            require(c["files"] == 5 and c["turns"] == 2963 and pre["actions_count"] == 5)
            require(
                c["actions_count"] == 1
                and c["deferred_check_owner"] == 2
                and c["deferred_incomplete_object"] == 2
            )
            require(pre["assignments"] == 2 and not c["assignments"])
        else:
            require(c["files"] == (3 if "-dev-" in name else 4))
            require(c["marked"] == (9 if "-dev-" in name else 20))
            require(c["with_review_count"] == c["mix_count"])
            for stage in ("actions", "with_review", "with_requests", "mix", "all"):
                require(0 <= c[stage + "_hit"] <= min(c["marked"], c[stage + "_count"]))
            require(c["with_review_count"] <= 6 * c["files"] + c["actions_count"])
        print(name, c["turns"], c["with_review_hit"], c["with_review_count"])
    for group, arms in data["rank"].items():
        old = arms["base"]
        require(old["files"] == {"train": 41, "dev": 9, "test": 9, "external": 16}[group])
        for r in arms.values():
            require(
                r["displayed"] == old["displayed"]
                and r["matches"] == old["matches"] + r["gained"] - r["lost"]
            )
            require(r["matches"] <= r["scored"] <= r["displayed"] <= r["files"] * 6)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    p.add_argument("--label", default="audio125")
    args = p.parse_args()
    if args.write:
        output = gather(args.label)
        validate(output)
        with DEST.open("x") as f:
            json.dump(output, f, indent=2)
            f.write("\n")
    else:
        validate(load(DEST))
