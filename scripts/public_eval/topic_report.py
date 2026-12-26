"""Verify pairing, failure transitions and aggregate counts with no source files."""

import argparse
import json
from collections import Counter

from scripts.public_eval.collect import sha
from scripts.public_eval.community_topics import CATEGORIES, MANIFEST, PUBLIC, ROOT, Y

DEST = PUBLIC / "topic-controls.json"
SPLITS = ("dev", "test")
STAGES = ("first", "next", "agenda124")


def read(p):
    return json.loads(p.read_text("utf-8"))


def check(d):
    def verify(cond):
        if not cond:
            raise ValueError("inconsistent topic controls")

    previous = read(PUBLIC / "outcomes-base.json")
    pilot = read(PUBLIC / "outcomes-first.json")
    totals = Counter()
    for split in SPLITS:
        initial = previous[split]
        current = d["final"][split]
        for record in (initial, pilot[split], current):
            verify(record["signature"] == initial["signature"])
            verify(record["sources"] == sha(MANIFEST) and record["yearbook"] == sha(Y))
            c = record["counts"]
            verify(c["aligned_titles"] == c["topics"] == c["in_input"])
            verify(c["files"] == c["date_found"] == c["removed"] == c["absent"])
            for field in CATEGORIES:
                r = record["results"][field]
                verify(0 <= r["hit"] <= r["citation"] <= r["answered"] <= r["queries"])
                verify(initial["results"][field]["queries"] == r["queries"])
                verify(
                    r["queries"]
                    + c.get("no_" + ("pending" if field == "pending" else "outcome"), 0)
                    == c["topics"]
                )
        for field in CATEGORIES:
            end = current["results"][field]
            verify(end["hit"] == end["queries"])
            totals.update({field: end["queries"]})
        c = current["counts"]
        verify(c["removed"] == c["removed_abstained"] and c["absent"] == c["absent_abstained"])
        verify(c["fake_speaker_lines"] == 0)
        totals.update(files=c["files"], records=c["topics"], negatives=c["absent"] + c["removed"])
        original = d["variants"]["first"][split]
        for stage in STAGES:
            trial = d["variants"][stage][split]
            verify(trial["signature"] == original["signature"])
            for kind, values in trial["results"].items():
                n = values["queries"]
                verify(original["results"][kind]["queries"] == n and 0 <= values["passed"] <= n)
                if stage == "agenda124":
                    verify(values["passed"] == n)
                    totals.update({kind: n})
    verify(totals["records"] == 723 and totals["files"] == 136)
    verify(totals["ambiguous"] == 73 and totals["two_topics"] == 579 and totals["table"] == 93)
    print(dict(totals))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.write:
        base = ROOT / "topics"
        result = {
            "final": {split: read(base / f"agenda124-{split}.json") for split in SPLITS},
            "variants": {
                stage: {split: read(base / f"controls-{stage}-{split}.json") for split in SPLITS}
                for stage in STAGES
            },
        }
        check(result)
        with DEST.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    else:
        check(read(DEST))


if __name__ == "__main__":
    main()
