"""Sensitivity of existing paired judgments to aliases, never an extra vote."""

import argparse
from collections import Counter

from scripts.public_eval import (
    round_gate as gate,
)
from scripts.public_eval import (
    round_ledger as ledger,
)
from scripts.public_eval import (
    round_report as report,
)
from scripts.public_eval import (
    round_rotation as rotation,
)
from scripts.public_eval import (
    round_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "round-agreement.json"


def match(left, right):
    return agreement([{"label": a, "other": b} for a, b in zip(left, right, strict=True)])


def mapping(receipt, baseline):
    which = receipt["order"]
    values = receipt["scores"]
    require(
        receipt["cut"] == baseline["cut"] == 1.75
        and len(values) == len(which) > 0
        and which == sorted(set(which))
        and all(type(i) is int and 0 <= i < len(baseline["codes"]) for i in which)
        and all(
            isinstance(s, str) and len(s) == 4 and set(s) <= set("ARU") and s[1] in "AR"
            for s in values
        ),
        "invalid alternate responses",
    )
    cost = receipt["cost"]
    require(
        cost["calls"] == len(values) * 2
        and 0 < cost["after_cache"] <= cost["tokens"]
        and cost["ms"] > 0,
        "impossible alternate reading cost",
    )
    return dict(zip(which, values, strict=True))


def evaluate(answers, unique, receipt, baseline, controls):
    shifted = mapping(receipt, baseline)
    n = len(unique)
    require(n + len(controls) == len(baseline["codes"]), "control positions shifted")
    tally = {}
    for j, (kind, edit, *_) in enumerate(controls, n):
        key = kind + (".changed" if edit else ".original")
        info = tally.setdefault(key, Counter())
        if j not in shifted:
            info["not_reversible"] += 1
            continue
        truth = "R" if edit else "A"
        before = baseline["codes"][j][1]
        after = shifted[j][1]
        info["n"] += 1
        info["original_correct"] += before == truth
        info["rotated_correct"] += after == truth
        info["switches"] += before != after
    results = {}
    candidates = [r for q in answers for r in q["statements"]]
    filtered = [r for r in candidates if r["slot"] - 1 in shifted]
    for key, group in (("unique", list(unique.values())), ("positions", candidates)):
        available = [r for r in group if r["slot"] - 1 in shifted]
        original = [r["other"] for r in available]
        perturbed = [shifted[r["slot"] - 1][1] for r in available]
        actual = [r["label"] for r in available]
        results[key] = dict(
            n=len(available),
            excluded=len(group) - len(available),
            transitions=Counter(
                a + b + c for a, b, c in zip(actual, original, perturbed, strict=True)
            ),
            original_match=match(actual, original),
            rotated_match=match(actual, perturbed),
            repeat=match(original, perturbed),
            by_type=Counter(
                r["grade"] for r, x in zip(available, perturbed, strict=True) if r["other"] != x
            ),
        )
    for name, keep in [
        ("eligible", filtered),
        ("same_second", [r for r in filtered if r["other"] == shifted[r["slot"] - 1][1]]),
        (
            "stable_both",
            [r for r in filtered if r["label"] == r["other"] == shifted[r["slot"] - 1][1]],
        ),
    ]:
        results[name] = {k: stats(keep, k) for k in gate.METHODS}
    return {"controls": tally, **results}


def compute():
    answers, unique, _, _ = ledger.load_results()
    rec = load(rotation.OUTPUT)
    require(rec["original"] == sha(wire.SECOND.read_bytes()), "alternate order for another study")
    values = evaluate(answers, unique, rec, load(wire.SECOND), load(wire.GRADE)["controls"])
    return dict(
        study=sha(report.OUT.read_bytes()), sample=sha(rotation.OUTPUT.read_bytes()), **values
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    data = compute()
    if p.parse_args().write:
        save(OUT, data)
    require(data == load(OUT), "changed recoding sensitivity")
    print(data["unique"]["repeat"], data["controls"])
