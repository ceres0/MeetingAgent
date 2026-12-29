"""Evaluate a topic-only diagnostic. A different view is not an independent reader."""

import argparse
from collections import Counter

from scripts.public_eval import scope_context as probe
from scripts.public_eval import scope_ledger
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "scope-topic.json"


def validate(receipt, amount):
    scores, cost = receipt["codes"], receipt["cost"]
    require(
        cost["calls"] == 2 * amount
        and len(scores) == amount
        and all(len(c) == 4 and c[1] in "AR" and set(c) <= set("ARU") for c in scores)
        and 0 < cost["after_cache"] <= cost["tokens"]
        and cost["ms"] > 0,
        "bad topic receipt",
    )
    return scores


def controls(values):
    scores = {}
    n = len(probe.TASKS)
    require(len(values) == 2 * n * len(probe.SLICES), "control count")
    for i, k in enumerate(probe.SLICES):
        section = values[(2 * i * n) : (2 * i * n + 2 * n)]
        good = [v[1] == "A" for v in section[::2]]
        reject = [v[1] == "R" for v in section[1::2]]
        scores[k] = dict(
            original=sum(good),
            edited=sum(reject),
            both=sum(a and b for a, b in zip(good, reject, strict=True)),
        )
    return dict(
        groups=scores, passed=all(min(v["original"], v["edited"]) >= 12 for v in scores.values())
    )


def calculate():
    v = load(probe.TABLE)
    base = load(probe.wire.SECOND)
    examples = list(probe.examples())
    extra = validate(v["extra"], len(examples))
    positions = v["changed"]
    updates = validate(v["topics"], len(positions))
    original = base["codes"] + extra
    require(
        v["original"] == sha(probe.wire.SECOND.read_bytes())
        and v["controls"] == sha(canonical(examples))
        and base["cut"] == v["limit"] == probe.THRESHOLD
        and all(type(j) is int and 0 <= j < len(original) for j in positions)
        and positions == sorted(set(positions))
        and [i - len(base["codes"]) for i in positions if i >= len(base["codes"])]
        == probe.changed(examples),
        "wrong prompts or positions",
    )
    n = len(load(probe.wire.GRADE)["entries"])
    other = original.copy()
    for i, code in zip(positions, updates, strict=True):
        other[i] = code
    assertive = controls(other[-len(examples) :])
    groups, slots, *_ = scope_ledger.load_results()
    require(
        len(slots) == n and len(base["codes"]) == n + probe.wire.PAIRS * 6, "different population"
    )
    candidates = [r for r in slots.values() if r["slot"] - 1 in positions]

    def audit(rows):
        reviewed = [r | {"other": other[r["slot"] - 1][1]} for r in rows]
        return dict(
            n=len(rows),
            before=agreement(rows),
            after=agreement(reviewed),
            matrix=dict(
                Counter(
                    a["label"] + a["other"] + b["other"]
                    for a, b in zip(rows, reviewed, strict=True)
                )
            ),
        )

    return dict(
        input=sha(probe.TABLE.read_bytes()),
        original=controls(extra),
        topics=assertive,
        comparable=assertive["passed"] and len(candidates) >= 20,
        modified=audit(candidates),
        all_unique=audit(list(slots.values())),
        all_positions=audit([r for q in groups for r in q["statements"]]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    arg = p.parse_args()
    data = calculate()
    if arg.write:
        save(OUT, data)
    require(data == load(OUT), "different diagnostic")
    print(data["comparable"], data["modified"], data["topics"])
