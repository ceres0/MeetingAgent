"""Cross-check the full source search against the blinded and rotated readings.

All variants are sensitivity analyses. In particular, reconstructing citations
and reading a claim with citations share a reader. They are not two votes.
"""

import argparse
from collections import Counter

from scripts.public_eval import (
    operators_checks as checks,
)
from scripts.public_eval import (
    operators_gate as gate,
)
from scripts.public_eval import (
    operators_ledger as ledger,
)
from scripts.public_eval import (
    operators_reconstruction as source,
)
from scripts.public_eval import (
    operators_report as report,
)
from scripts.public_eval import (
    operators_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.round_agreement import mapping
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "operators-reliability.json"


def evaluate(row, search, rotated):
    proof = {"covered": "A", "unclear": "U", "missing": "R", "unsupported": "R"}[search]
    label = row["label"]
    second = row["other"]
    agreement = label == second and label in "AR"
    agrees_source = proof == label and label in "AR"
    return dict(
        source=agrees_source,
        shared=agreement,
        source_shared=agreement and agrees_source,
        stable=agreement and agrees_source and row["calibrated_stable"] and rotated == label,
        mismatch=proof != label and proof != "U" and label != "U",
        unjudged=proof == "U" or label == "U",
    )


def sensitivity(records, by_position, other):
    names = ("source", "shared", "source_shared", "stable", "mismatch", "unjudged")
    count = Counter()
    subsets = {k: [] for k in names}
    disagreements = []
    for row in records:
        slot = row["slot"]
        group = by_position[slot]
        voting = other.get(slot - 1)
        flags = evaluate(row, group, voting[1] if voting else None)
        count[group + "_" + row["label"] + row["other"]] += 1
        for key, ok in flags.items():
            if ok:
                subsets[key].append(row)
        if flags["mismatch"]:
            disagreements.append(slot)
    return dict(
        n=len(records),
        matrix=count,
        disagreements=sorted(set(disagreements)),
        slices={
            key: dict(n=len(group), by_mode={m: stats(group, m) for m in gate.METHODS})
            for key, group in subsets.items()
        },
    )


def calculate():
    replies, unique, _, _ = ledger.load_results()
    marks = load(source.FORM)
    primary = load(wire.GRADE)
    require(source.calculate() == load(source.REPORT), "changed source-first results")
    positions = source.selected(primary["requests"])
    require(
        len(unique) == len(positions) == len(marks["readings"])
        and {s for _, s in positions} == set(unique),
        "missing source judgments",
    )
    lookup = {
        s: source.classify(v, unique[s]["refs"])
        for (_, s), v in zip(positions, marks["readings"], strict=True)
    }
    alternate = load(checks.ALT)
    require(alternate["original"] == sha(wire.SECOND.read_bytes()), "changed alternate reader")
    other = mapping(alternate, load(wire.SECOND))
    rows = [r for q in replies for r in q["statements"]]
    table = sensitivity(rows, lookup, other)
    # Keep the original vote in every report. This stricter diagnostic
    # requires both the earlier error family and a common source turn.
    checks_by_slot = load(source.REPORT)["diagnoses"]["by_slot"]

    def specific(row):
        if row["label"] == "A":
            return lookup[row["slot"]] == "covered"
        verdict = checks_by_slot.get(str(row["slot"]))
        return bool(verdict and verdict[0] == verdict[1] and verdict[2])

    consistent = [r for r in rows if specific(r)]
    compare = load(report.OUT)
    require(
        table["slices"]["shared"]["by_mode"] == compare["shared"], "different agreement denominator"
    )
    return dict(
        study=sha(report.OUT.read_bytes()),
        source=sha(source.REPORT.read_bytes()),
        alternate=sha(checks.ALT.read_bytes()),
        same_issue=sensitivity(consistent, lookup, other),
        positions=table,
        unique=sensitivity(list(unique.values()), lookup, other),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    data = calculate()
    if a.write:
        save(OUT, data)
    require(load(OUT) == data, "changed reliability analysis")
    print({k: v["n"] for k, v in data["positions"]["slices"].items()})
