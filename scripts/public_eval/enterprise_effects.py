"""Blind language sensitivity and leave-one-out comparisons on identical responses.

No raw text or embedding is needed to recompute the published summaries.
During local capture, replay every alternative through the actual API.
"""

import argparse
import json
from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

from meeting_agent.studio import claim_guard, grounding, qualifiers
from scripts.public_eval.enterprise_archive import WORK, canonical, sha
from scripts.public_eval.enterprise_replay import fresh, numbers
from scripts.public_eval.enterprise_verify import (
    PUBLIC,
    expand,
    load,
    outcome,
    paired,
    read,
    require,
    sources,
)

STAGES = ("sealed", "long")
VARIANTS = ("no_model", "no_metrics", "no_alias", "no_scope", "old")


def replay_variant(stage, name):
    def none(source, claim):
        return None, None

    def identity(source, claim):
        return source, claim

    decisions = []
    with ExitStack() as stack:
        if name in {"no_model", "old"}:
            stack.enter_context(patch.object(qualifiers, "changes", return_value=[]))
        if name in {"no_metrics", "old"}:
            stack.enter_context(patch.object(claim_guard, "measure_issue", none))
        if name in {"no_alias", "old"}:
            stack.enter_context(patch.object(grounding, "equivalent_notation", identity))
        if name == "no_scope":

            def original(source, claim):
                items = list(qualifiers.changes(source, claim))
                if not items or qualifiers.margin(qualifiers.pooled(items)) < qualifiers.THRESHOLD:
                    return None, None
                focus = max(items, key=lambda x: qualifiers.margin(x.feature))
                return "qualifier_" + focus.family, None

            stack.enter_context(patch.object(claim_guard, "review_change", original))
        if name == "old":
            stack.enter_context(patch.object(claim_guard, "review_change", none))
        for row in fresh(stage):
            decisions.append(int(row["before"] == "pass"))
    return "".join(map(str, decisions))


def pair(rows):
    result = {}
    for name in ("before", "after"):
        stats = numbers(rows, name)
        result[name] = {
            k: stats[k] for k in ("A", "R", "U", "X", "miss", "false", "usable", "cost")
        }
    return result


def sensitivity(rows, record):
    first = [r["label"] for r in rows]
    second = list("".join(record["second"]))
    require(len(second) == len(first) and set(second) <= set("ARUX"), "wrong reader labels")
    require(
        all((a == "X") == (b == "X") for a, b in zip(first, second, strict=True)),
        "no answer mismatch",
    )
    basis = set(record["basis_only"])
    require(
        len(basis) == len(record["basis_only"])
        and all(type(i) is int and 1 <= i <= len(rows) and first[i - 1] == "R" for i in basis),
        "bad basis exclusion",
    )
    matrix = Counter(a + b for a, b in zip(first, second, strict=True))
    n = len(first)
    same = sum(matrix[k + k] for k in "ARUX")
    expected = sum(first.count(k) * second.count(k) for k in "ARUX")
    kappa = (n * same - expected) / (n * n - expected) if expected != n * n else None
    results = {
        "matrix": dict(matrix),
        "equal": same,
        "n": n,
        "kappa": round(kappa, 4) if kappa is not None else None,
    }
    labels = {
        "primary": first,
        "second": second,
        "consensus": [a if a == b else "U" for a, b in zip(first, second, strict=True)],
        "without_basis": ["U" if i in basis else a for i, a in enumerate(first, 1)],
    }
    for key, values in labels.items():
        results[key] = pair([dict(r, label=v) for r, v in zip(rows, values, strict=True)])
    require(set(record["ablations"]) == set(VARIANTS), "missing ablation")
    results["ablations"] = {}
    for method in VARIANTS:
        bits = record["ablations"][method]
        require(len(bits) == len(rows) and set(bits) <= set("10"), "wrong decision vector")
        if method == "old":
            require(
                all(
                    (row["before"] == "pass") == (v == "1")
                    for row, v in zip(rows, bits, strict=True)
                ),
                "unexplained change from 1.43",
            )
        edit = [
            dict(row, after="pass" if value == "1" else "stop")
            for row, value in zip(rows, bits, strict=True)
        ]
        results["ablations"][method] = pair(edit)["after"]
    return results


def run(stage, capture):
    dest = PUBLIC / f"enterprise-{stage}-effects.json"
    original = outcome(stage, "1.46.0")
    sample = sources()[stage]
    reader = read(stage + "-reading")
    paired(original, reader, sample)
    rows = expand(original["table"], reader, sample)
    if capture:
        annotations = load(WORK / f"{stage}-audit.json")
        require(annotations["primary"] == reader["labels"], "primary labels changed")
        record = {
            "second": annotations["second"],
            "basis_only": annotations["basis_only"],
            "ablations": {key: replay_variant(stage, key) for key in VARIANTS},
        }
        record["sensitivity"] = sensitivity(rows, record)
        if not dest.exists():
            dest.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        require(load(dest) == record, "changed experiment")
    record = load(dest)
    receipt = read(stage + "-audit")
    expected = {
        "primary": reader["labels"],
        "second": record["second"],
        "basis_only": record["basis_only"],
    }
    require(
        receipt["digest"] == sha(canonical(expected)) and receipt["answers"] == len(rows),
        "unsealed reader decisions",
    )
    results = sensitivity(rows, record)
    require(record["sensitivity"] == results, "changed statistics")
    print(stage, results["equal"], results["n"], results["kappa"])
    for key in ("primary", "second", "consensus", "without_basis"):
        print(key, [(v["miss"], v["R"], v["false"], v["A"]) for v in results[key].values()])
    print({k: (v["miss"], v["false"]) for k, v in results["ablations"].items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", choices=STAGES)
    opts = p.parse_args()
    for s in (opts.capture,) if opts.capture else STAGES:
        run(s, bool(opts.capture))
