"""Verify exact pairing and render aggregate numeric checks. No source text."""

import argparse
import re
from collections import Counter

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import load, write

SETS = {
    "development": ["stats-train", "stats-dev", "environment", "briefing-dev"],
    "withheld": ["stats-test", "briefing-test", "briefing-later", "earlier-test", "hk-test"],
    "history": ["history-test"],
}


def paired(runs, block, source):
    values = [load(OUT / folder / f"{block}-{source}.json") for folder in runs]
    if len({v["signature"] for v in values}) != 1:
        raise ValueError(f"non-paired sample: {block} {source}")
    sizes = [
        {k: row["pairs"] for k, row in v["kinds"].items()}
        if block == "numbers"
        else v["counts"].get("pairs", 0)
        for v in values
    ]
    if any(n != sizes[0] for n in sizes):
        raise ValueError("mismatched counts")
    return values


def combine(records):
    out = {}
    for group, sets in SETS.items():
        counts = {}
        for source in sets:
            for kind, data in records[source].items():
                counts.setdefault(kind, Counter()).update(data)
        totals = Counter()
        for row in counts.values():
            totals.update(row)
        out[group] = {"categories": {k: dict(v) for k, v in counts.items()}, "total": dict(totals)}
    return out


def natural(old, new):
    left, right = [load(OUT / run / "natural.json") for run in [old, new]]
    result = {}
    for split, record in left["sets"].items():
        x = record["rows"]
        y = right["sets"][split]["rows"]
        if [r[:2] for r in x] != [r[:2] for r in y]:
            raise ValueError("non-paired references")
        counts = Counter(a[-1] + " to " + b[-1] for a, b in zip(x, y, strict=True))
        result[split] = {
            "count": len(x),
            "signature": digest(str([r[:2] for r in x])),
            "transitions": dict(counts),
        }
    return {"codes": [left["code"], right["code"]], "results": result}


def report(baseline, candidate, references):
    versions = ("baseline", "candidate")
    out = {"sets": SETS, "codes": {}, "reference_answers": natural(references, candidate)}
    for block in ["numbers", "cross-numbers", "whole-numbers"]:
        signatures = {}
        data = {k: {} for k in versions}
        for source in sum(SETS.values(), []):
            values = paired([baseline, candidate], block, source)
            signatures[source] = values[0]["signature"]
            for version, v in zip(versions, values, strict=True):
                if out["codes"].setdefault(version, v["code"]) != v["code"]:
                    raise ValueError("mixed revisions")
                if block == "numbers":
                    data[version][source] = v["kinds"]
                    if version == "candidate":
                        out.setdefault("inputs", {})[source] = {
                            k: v[k] for k in ("records", "with_probes", "distinct_originals")
                        }
                else:
                    fields = dict(v["counts"])
                    # Joining true fragments can itself change the referent.
                    fields["unchanged_value_blocked"] = fields.pop("false_alarm", 0)
                    data[version][source] = {"joined": fields}
        out[block] = {"signatures": signatures, **{k: combine(v) for k, v in data.items()}}
    if out["codes"]["candidate"] != out["reference_answers"]["codes"][-1]:
        raise ValueError("reference check used a different candidate")
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True)
    p.add_argument("--candidate", required=True)
    p.add_argument("--references", required=True)
    args = p.parse_args()
    if not all(re.fullmatch(r"[\w-]{1,50}", v) for v in vars(args).values()):
        p.error("unsafe name")
    write(
        OUT / args.candidate / "numbers.json",
        report(args.baseline, args.candidate, args.references),
    )
