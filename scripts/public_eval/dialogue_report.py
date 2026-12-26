"""Public, paired totals for full prompts, suffixes and removed answers."""

import argparse
import re
from collections import Counter

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.field_dialogue import SOURCES
from scripts.public_eval.summarize import load, write


def report(before, after):
    out = {"sources": {}}
    groups = {"before": {}, "after": {}}
    for name in SOURCES:
        row = out["sources"][name] = {}
        for version, folder in [("before", before), ("after", after)]:
            data = load(OUT / folder / f"dialogue-{name}.json")
            if data["source"] != name or data["code"] != out.setdefault(version, data["code"]):
                raise ValueError("mixed snapshots")
            for k in ["signature", "records"]:
                if row.setdefault(k, data[k]) != data[k]:
                    raise ValueError("unpaired input")
            row[version] = data["counts"]
            for mode, result in data["counts"].items():
                if result.get("n") != row["before"][mode].get("n"):
                    raise ValueError("question count changed")
                groups[version].setdefault(mode, Counter()).update(result)
    out["groups"] = sum(row["records"] for row in out["sources"].values())
    out["counts"] = {
        version: {k: dict(v) for k, v in modes.items()} for version, modes in groups.items()
    }
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True)
    p.add_argument("--candidate", required=True)
    opts = p.parse_args()
    if not all(re.fullmatch(r"[\w-]{1,50}", n) for n in vars(opts).values()):
        p.error("invalid run")
    write(OUT / opts.candidate / "dialogue.json", report(opts.baseline, opts.candidate))
