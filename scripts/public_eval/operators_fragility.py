"""How many disputed statements could reverse either half of a paired result?

One edit changes the interpretation of a whole distinct slot, including any
duplicates, to an alternative actually supplied by the source search or a
reader. Ambiguous labels may be resolved but cannot erase an explicit vote.
No alternative is used to select the release.
"""

import argparse
from collections import defaultdict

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
from scripts.public_eval.round_agreement import mapping
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "operators-fragility.json"


def first_change(weights):
    """Smallest number of independent substitutions that flips a nonpositive sum."""
    total = sum(a for a, _ in weights)
    lower = sum(min(a, *b) if b else a for a, b in weights)
    upper = sum(max(a, *b) if b else a for a, b in weights)
    initial = total <= 0
    swing = []
    for base, alternatives in weights:
        best = max(((x - base) if initial else (base - x) for x in alternatives), default=0)
        if best > 0:
            swing.append(best)
    n = None
    trial = total
    for k, step in enumerate(sorted(swing, reverse=True), 1):
        trial += step if initial else -step
        if (trial <= 0) != initial:
            n = k
            break
    return dict(current=total, best=lower, worst=upper, passes=initial, minimum=n)


def stress(rows, alternatives, mode, ref):
    # For the same labels and denominators both sides compare integer counts.
    # budget <= 0 includes equality. miss + 1 <= 0 requires a strict reduction.
    groups = defaultdict(list)
    for row in rows:
        groups[row["slot"]].append(row)
    blocks = []
    risks = [(1, [])]
    disputed = 0
    for k, items in groups.items():
        base = items[0]["label"]
        require(all(x["label"] == base for x in items), "different duplicate labels")
        labels = alternatives[k] - {base}
        require(labels <= set("AR") and base in "ARU", "unexpected alternative")
        n = len(items)
        delta = sum(int(a[mode] == "stop") - int(a[ref] == "stop") for a in items)
        disputed += bool(labels)
        fp = 100 * delta - 2 * n
        blocks.append((fp if base == "A" else 0, [fp if g == "A" else 0 for g in labels]))
        risks.append((-delta if base == "R" else 0, [-delta if g == "R" else 0 for g in labels]))
    return dict(
        distinct=len(groups), disputed=disputed, fp=first_change(blocks), miss=first_change(risks)
    )


def calculate():
    replies, unique, _, _ = ledger.load_results()
    form = load(source.FORM)
    ballot = load(wire.GRADE)
    positions = source.selected(ballot["requests"])
    require(
        form["positions"] == [list(k) for k in positions]
        and source.calculate() == load(source.REPORT),
        "changed reference form",
    )
    original = load(wire.SECOND)
    alternate = load(checks.ALT)
    require(alternate["original"] == sha(wire.SECOND.read_bytes()), "wrong reader")
    rotated = mapping(alternate, original)
    alternatives = {}
    for (_, slot), answer in zip(positions, form["readings"], strict=True):
        row = unique[slot]
        kind = source.classify(answer, row["refs"])
        candidates = {row["other"]}
        if kind != "unclear":
            candidates.add("A" if kind == "covered" else "R")
        if slot - 1 in rotated:
            candidates.add(rotated[slot - 1][1])
        alternatives[slot] = candidates
    rows = [t for r in replies for t in r["statements"]]
    base = load(report.OUT)
    scores = base["scores"]
    tests = {}
    for mode in gate.ARMS:
        tests[mode] = {}
        for ref in ("previous", "old", "compared", "mid_fixed", "uniform", "joint"):
            result = stress(rows, alternatives, mode, ref)
            a, b = scores[mode], scores[ref]
            require(
                result["fp"]["current"] == 100 * (a["false"] - b["false"]) - 2 * a["A"]
                and result["miss"]["current"] == 1 + a["miss"] - b["miss"],
                "different paired result",
            )
            tests[mode][ref] = result
    return dict(
        study=sha(report.OUT.read_bytes()),
        reference=sha(source.REPORT.read_bytes()),
        reader=sha(checks.ALT.read_bytes()),
        analyses=tests,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    data = calculate()
    if p.parse_args().write:
        save(OUT, data)
    require(data == load(OUT), "different label sensitivity")
    print(data["analyses"][gate.ARMS[0]]["previous"])
