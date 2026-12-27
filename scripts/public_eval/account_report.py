"""Verify per-file account counts and disclosure comparisons, no source records are required."""

import argparse
import json

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.handwritten import DEST, REV

TARGET = PUBLIC / "account-redaction.json"
SPLITS = ("dev", "test")
VARIANTS = ("baseline", "accounts", "handlefinal")
KINDS = ("preview", "markdown", "text", "json")


def load(name):
    return json.loads((DEST / (name + ".json")).read_text("utf-8"))


def gather():
    data = {"source": REV, "repeated": {k: load("repeated-" + k) for k in VARIANTS[1:]}}
    for split in SPLITS:
        stage = {}
        for label in VARIANTS:
            row = load(label + "-" + split)
            if row["source"] != REV:
                raise ValueError("changed corpus")
            stage[label] = {
                **row["privacy"],
                "files": row["events"]["files"],
                "input": row["inputs"],
            }
        data[split] = stage
    return data


def verify(data):
    def check(v):
        if not v:
            raise ValueError("inconsistent account protection result")

    check(data["source"] == REV)
    n = 0
    for split in SPLITS:
        records = data[split]
        before = records["baseline"]
        n += before["handles"]
        check(before["files"] == {"dev": 505, "test": 365}[split])
        for stage in VARIANTS:
            r = records[stage]
            check(
                all(r[k] == before[k] for k in ("files", "input", "handles", "files_with_handles"))
            )
            for s in KINDS:
                check(0 <= r[s + "_affected"] <= r["files_with_handles"] <= r["files"])
                check(r[s + "_affected"] <= r[s + "_visible"] <= r["handles"])
                if stage != "baseline":
                    check(r[s + "_visible"] == 0)
        a, b = (data["repeated"][v][split] for v in VARIANTS[1:])
        check(a["identifiers"] == b["identifiers"] and a["before"] == b["before"])
        check(0 < b["before"] and 0 < a["visible"] <= b["before"])
        check(b["visible"] == b["remaining"] == b["affected"] == 0)
    check(n == 6720)
    print("verified", n, "file-specific account markers across four outputs")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = gather() if args.write else json.loads(TARGET.read_text("utf-8"))
    verify(data)
    if args.write:
        TARGET.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
