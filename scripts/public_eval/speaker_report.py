"""Reconcile aggregate-only anonymous speaker suggestions with their denominators."""

import argparse
import json

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.speaker_probe import DIGEST, OUT
from scripts.public_eval.speech_data import sha
from scripts.public_eval.speech_long import LONG

REPORT = PUBLIC / "speaker-groups.json"
CHOICES = {"zh": "halves_85_3", "en": "full_85_3"}
COLUMNS = {"anchors", "offered", "found", "contaminated", "proposals", "correct", "uncertain"}
COUNTS = {"segments", "eligible", "anchors", "possible", "ambiguous", "files", "windows"}
DEV = {"zh": 3, "en": 3}
TEST = {"zh": 2, "en": 4}


def read(file):
    return json.loads(file.read_text(encoding="utf-8"))


def collect():
    tables = {}
    for lang in CHOICES:
        dev = read(OUT / f"dev-{lang}.json")
        repeat = read(OUT / f"dev-consistent-{lang}.json")
        if dev["counts"] != repeat["counts"]:
            raise ValueError("different calibration inputs")
        for name, value in repeat["runs"].items():
            if name in dev["runs"] and value != dev["runs"][name]:
                raise ValueError("inconsistent repeat")
            dev["runs"][name] = value
        tables["dev_" + lang] = dev
        tables["test_" + lang] = read(OUT / f"test-consistent-{lang}.json")
    return {"model": DIGEST, "recordings": sha(LONG), "selected": CHOICES, "tables": tables}


def require(cond):
    if not cond:
        raise ValueError("unexpected speaker study")


def validate(data):
    require(set(data) == {"model", "recordings", "selected", "tables"})
    require(
        data["model"] == DIGEST and data["recordings"] == sha(LONG) and data["selected"] == CHOICES
    )
    require(set(data["tables"]) == {"test_zh", "test_en", "dev_zh", "dev_en"})
    for group, table in data["tables"].items():
        split, lang = group.split("_")
        c = table["counts"]
        require(set(c) in (COUNTS, COUNTS | {"skipped"}))
        require(all(type(v) is int and v >= 0 for v in c.values()))
        require(
            c["files"] == (DEV if split == "dev" else TEST)[lang] and c["windows"] == 5 * c["files"]
        )
        require(c["eligible"] == c["anchors"] + c.get("skipped", 0) <= c["segments"])
        require(c["possible"] <= c["eligible"] - c["ambiguous"])
        runs = table["runs"]
        base = {"adjacent", "full_0_1", "full_85_3", "halves_85_3"}
        require(base <= runs.keys())
        if split == "test":
            require(set(runs) == base)
        for key, row in runs.items():
            require(set(row) == COLUMNS and all(type(v) is int and v >= 0 for v in row.values()))
            width = 1 if key == "adjacent" else int(key.split("_")[-1])
            require(width in (1, 3) and row["anchors"] == c["anchors"])
            require(row["found"] <= c["possible"] and row["found"] <= row["correct"])
            require(row["found"] <= row["offered"] <= c["anchors"])
            require(row["offered"] <= row["proposals"] <= width * row["offered"])
            errors = row["proposals"] - row["correct"]
            require(
                row["uncertain"] <= errors
                and row["contaminated"] <= errors <= width * row["contaminated"]
            )
            require(row["offered"] - row["found"] <= row["contaminated"] <= row["offered"])
        decision = runs[CHOICES[lang]]
        print(
            group,
            "correct/proposed",
            decision["correct"],
            decision["proposals"],
            "found/possible",
            decision["found"],
            c["possible"],
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.write:
        result = collect()
        validate(result)
        with REPORT.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    else:
        validate(read(REPORT))
