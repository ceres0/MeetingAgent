"""Reconstruct the deployed parameters and out-of-fold diagnostics from numeric receipts.

Later cohorts are never used by this recipe. Leaving out a group or study
refits the two new views. Earlier scorers and design choices remain fixed.
"""

import argparse
from collections import Counter
from math import isfinite

from meeting_agent.studio import slot_router as policy
from meeting_agent.studio import slot_weights
from scripts.public_eval import (
    anchor_fit,
)
from scripts.public_eval import (
    roundtables_observations as feature,
)
from scripts.public_eval import (
    roundtables_regression as regression,
)
from scripts.public_eval.anchor_regression import gate
from scripts.public_eval.clause_regression import summary
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RECIPE = (5.0, 3, 42, 0.18, 3.5)
OUT = PUBLIC / "roundtables-fit.json"


def models(rows, structural):
    import numpy as np

    data = [r[:-1] + [policy.structure(r[-1])] for r in rows] if structural else rows
    names, x, y, _ = anchor_fit.features_for(data)
    weights = np.array([1.65 if r[4] in ("主体", "暗因") else 1.0 for r in data])

    def fit(mask):
        u = x[mask]
        v = y[mask]
        w = weights[mask]
        beta = anchor_fit.logit(u, v, w, RECIPE[0])
        line = {
            n: round(float(z), 6) for n, z in zip(names, beta, strict=True) if abs(z) >= 0.0000005
        }
        bins = anchor_fit.thresholds(names, u)
        trees = anchor_fit.boost(np.ones(len(u), bool), v, w, bins, RECIPE)
        return line, trees

    fitted = fit(np.full(len(rows), True))
    require(
        fitted == (slot_weights.STRUCTURE if structural else slot_weights.FULL),
        "fitted parameters changed",
    )

    def run(testsets):
        out = [None] * len(data)
        for test in testsets:
            model = fitted if test.all() else fit(~test)
            for i in np.flatnonzero(test):
                require(out[i] is None, "duplicate test")
                out[i] = policy.estimate(data[i][-1], model)
        require(all(z is not None and isfinite(z) for z in out), "incomplete out-of-fold coverage")
        return out

    group = np.array([q[2] % 5 for q in data])
    sets = np.array([q[1] for q in data])
    full = np.ones(len(rows), bool)
    scores = dict(
        fitted=run([full]),
        held_group=run([group == k for k in range(5)]),
        held_study=run([sets == k for k in sorted(set(sets))]),
    )
    return len(names) - 1, scores


def auc(rows, scores):
    a = [s for s, r in zip(scores, rows, strict=True) if r[3] in "AP"]
    b = [s for s, r in zip(scores, rows, strict=True) if r[3] not in "AP"]
    return round(sum((u > v) + 0.5 * (u == v) for u in b for v in a) / (len(a) * len(b)), 5)


def fields(values, prefix):
    return {key[len(prefix) :]: v for key, v in values.items() if key.startswith(prefix)}


def vote(context, values, estimate, independent, delta):
    kind, score, _, cut, focus, signal, channel = context
    return bool(
        policy.decision(
            kind,
            score,
            cut,
            focus,
            signal,
            fields(values, "a_"),
            channel,
            fields(values, "w_"),
            estimate,
            independent,
            delta,
        )
    )


def assess(rows, fold, primary, confirm, study):
    # Use complete service outcomes for people outside the training
    # population and for all non-delegated, deterministic safeguards.
    lookup = {}
    direct = Counter()
    for row, a, b in zip(rows, primary, confirm, strict=True):
        t = tuple(row[0])
        require(t not in lookup, "repeated slot")
        lookup[t] = (row, a, b)
        direct[row[8][6]] += 1

    def evaluate(mode):
        ledger = []
        for i, request in enumerate(study):
            base = request[mode]
            actions = list(base)
            for j, original in enumerate(base):
                if (i, j) not in lookup:
                    continue
                r, z, p = lookup[i, j]
                withdraw = vote(r[8], r[-1], z, p, policy.PROFILE[mode])
                if fold == "fitted":
                    require(withdraw == (original == 1), "predicted action drift")
                actions[j] = int(withdraw)
            ledger.append(request | {"result": actions})
        bad = []
        panels = {}
        for key in regression.PANELS:
            area, _, single = key.partition("_")
            subset = [
                r for r in ledger if r["panel"] == area and (not single or len(r["previous"]) == 1)
            ]
            new = summary(subset, "result")
            failures = [
                k
                for k, v in gate(
                    new, summary(subset, "previous"), summary(subset, "original")
                ).items()
                if not v
            ]
            if failures:
                bad.append([key, failures])
            panels[key] = new
        return dict(aggregate=summary(ledger, "result"), panels=panels, failed=bad)

    return dict(
        all_features_auc=auc(rows, primary),
        alignment_auc=auc(rows, confirm),
        channels=direct,
        decisions={m: evaluate(m) for m in regression.ARMS},
    )


def build():
    data = feature.restore()
    study, _ = regression.expand()
    width, first = models(data, False)
    size, second = models(data, True)
    scores = {k: assess(data, k, first[k], second[k], study) for k in first}
    return dict(
        training=len(data),
        columns=[width, size],
        recipe=list(RECIPE),
        scores=scores,
        inputs=sha(feature.DATA.read_bytes()),
        service=sha(regression.DATA.read_bytes()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    result = build()
    if args.capture:
        save(OUT, result)
    require(result == load(OUT), "changed validation")
    print(result["training"], result["columns"])
    for k, r in result["scores"].items():
        print(
            k,
            r["all_features_auc"],
            r["alignment_auc"],
            [a["failed"] for a in r["decisions"].values()],
        )
