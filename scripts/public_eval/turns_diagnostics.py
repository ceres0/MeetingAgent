"""Audit how a decision depends on the labels and the sample, after sealing.

Use the same order and confidence definitions as study ten. This single-process
CLI switches immutable study paths only for the duration of a diagnostic.
"""

import argparse
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import (
    round_agreement as alias,
)
from scripts.public_eval import (
    round_rotation as rotation,
)
from scripts.public_eval import (
    round_stability as comparison,
)
from scripts.public_eval import (
    round_uncertainty as limits,
)
from scripts.public_eval import (
    turns_encoder as third,
)
from scripts.public_eval import (
    turns_gate as gate,
)
from scripts.public_eval import (
    turns_ledger as ledger,
)
from scripts.public_eval import (
    turns_report as report,
)
from scripts.public_eval import (
    turns_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "turns-candidate.md"
ALT = PUBLIC / "turns-rotated-reader.json"
OUT = PUBLIC / "turns-agreement.json"


def bert(replies, records, controls, base):
    n = len(records)
    reading = third.assessment(load(third.OUT), n + len(controls))
    test = {}
    for j, (kind, side, *_) in enumerate(controls, n):
        name = kind + (".edited" if side else ".plain")
        count = test.setdefault(name, Counter())
        count["all"] += 1
        if j not in reading:
            continue
        count["eligible"] += 1
        count["right"] += reading[j][0] == ("R" if side else "A")
    ordered = [records[i] for i in range(1, n + 1) if i - 1 in reading]
    rows = [s for r in replies for s in r["statements"] if s["slot"] - 1 in reading]
    report = {}
    for k, items in (("unique", ordered), ("positions", rows)):
        predicted = [reading[s["slot"] - 1][0] for s in items]
        primary = [s["label"] for s in items]
        second = [s["other"] for s in items]
        report[k] = dict(
            n=len(items),
            primary_encoder=alias.match(primary, predicted),
            secondary_encoder=alias.match(second, predicted),
            primary_secondary=alias.match(primary, second),
            transitions=Counter("".join(q) for q in zip(primary, second, predicted, strict=True)),
        )

    def agreement(r):
        return r["label"] == r["other"] == reading[r["slot"] - 1][0]

    # Separate high-confidence support/contradiction from neutral. The
    # reference choice and deployment gates never consume the encoder vote.
    sets = {
        "all_available": rows,
        "three_same": [s for s in rows if agreement(s)],
        "strong_three": [
            s for s in rows if agreement(s) and reading[s["slot"] - 1][1] == s["label"]
        ],
        "stable_three": [
            s for s in rows if agreement(s) and base.get(s["slot"] - 1, "--")[1] == s["label"]
        ],
    }
    return dict(
        input=sha(third.OUT.read_bytes()),
        controls=test,
        **report,
        scores={name: {m: stats(group, m) for m in gate.METHODS} for name, group in sets.items()},
    )


def readings():
    replies, unique, _, _ = ledger.load_results()
    alternate = load(ALT)
    require(alternate["original"] == sha(wire.SECOND.read_bytes()), "different ballot")
    primary = load(wire.GRADE)
    secondary = load(wire.SECOND)
    controls = primary["controls"]
    with patch.object(alias, "gate", gate):
        summary = alias.evaluate(replies, unique, alternate, secondary, controls)
    independent = bert(replies, unique, controls, alias.mapping(alternate, secondary))
    return dict(
        study=sha(report.OUT.read_bytes()),
        sample=sha(ALT.read_bytes()),
        encoder=independent,
        **summary,
    )


def stability():
    replies, *_ = ledger.load_results()
    record = load(report.OUT)
    table = {}
    for mode in gate.ARMS:
        table[mode] = {}
        for ref in (*gate.BASES, *comparison.FIXED):
            info = comparison.series(replies, mode, ref)
            v = record["scores"][mode]
            base = record["scores"][ref]
            require(
                info["overall"]["miss"] == base["miss"] - v["miss"]
                and info["overall"]["wrong"] == v["false"] - base["false"]
                and info["overall"]["errors"] == base["errors"] - v["errors"]
                and info["groups"] == load(wire.inputs.SAMPLE)["clusters"],
                "series or action mismatch",
            )
            table[mode][ref] = info
    return dict(
        plan=sha(PLAN.read_bytes()),
        study=sha(report.OUT.read_bytes()),
        family=comparison.FAMILY,
        table=table,
    )


def inspect(write):
    with patch.multiple(limits, round_ledger=ledger, round_report=report, gate=gate, PLAN=PLAN):
        exposure = limits.calculate()
    for f, v in [
        (OUT, readings()),
        (PUBLIC / "turns-uncertainty.json", exposure),
        (PUBLIC / "turns-leave-one.json", stability()),
    ]:
        if write:
            save(f, v)
        require(load(f) == v, "changed diagnostic")
        print("checked", f.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--reader", type=Path)
    group.add_argument("--seal", action="store_true")
    group.add_argument("--write", action="store_true")
    args = p.parse_args()
    with patch.multiple(rotation, wire=wire, OUTPUT=ALT):
        if args.seal:
            rotation.seal()
        elif args.reader:
            rotation.read(args.reader)
        else:
            inspect(args.write)
