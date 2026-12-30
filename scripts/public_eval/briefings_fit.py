"""Refit the supplemental model without using future claims, panels or actions.

Every held-out score is inserted only at positions reached by that model.
A complete fitted replay has to agree with the service on every action,
including advisory and missing-answer codes.
"""

import argparse
from collections import Counter
from math import isfinite

from meeting_agent.studio import (
    assertion_router,
    premise_map,
    premise_weights,
)
from meeting_agent.studio import (
    premise_policy as policy,
)
from scripts.public_eval import (
    anchor_fit,
    roundtables_regression,
    roundtables_service,
)
from scripts.public_eval import (
    briefings_features as features,
)
from scripts.public_eval import (
    briefings_regression as regression,
)
from scripts.public_eval.anchor_regression import gate
from scripts.public_eval.clause_regression import summary
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.roundtables_fit import auc
from scripts.public_eval.semantic_runner import save

RECIPE = (6.0, 3, 44, 0.18, 4.0)
OUT = PUBLIC / "briefings-fit.json"


def model(rows):
    import numpy as np

    names, x, y, _ = anchor_fit.features_for(rows)
    known = np.array([r[3] != "U" for r in rows])
    weights = np.array([1.35 if r[4] in ("主体", "暗因") else 1.0 for r in rows])

    def train(allowed):
        index = allowed & known
        z, w, t = x[index], weights[index], y[index]
        beta = anchor_fit.logit(z, t, w, RECIPE[0])
        linear = {
            name: round(float(v), 6)
            for name, v in zip(names, beta, strict=True)
            if abs(v) >= 0.0000005
        }
        trees = anchor_fit.boost(
            np.ones(len(z), bool), t, w, anchor_fit.thresholds(names, z), RECIPE
        )
        return linear, trees

    all_rows = np.ones(len(rows), bool)
    expected = train(all_rows)
    require(expected == premise_weights.SUPPORT, "different local coefficients")

    def evaluate(subsets):
        values = [None] * len(rows)
        for holdout in subsets:
            parameters = expected if holdout.all() else train(~holdout)
            for i in np.flatnonzero(holdout):
                require(values[i] is None, "overlap")
                a, b = assertion_router.evaluate(rows[i][-1], *parameters)
                values[i] = round(0.3 * a + 0.7 * b, 6)
        require(all(z is not None and isfinite(z) for z in values), "incomplete fit")
        return values

    bins = np.array([v[2] % 5 for v in rows])
    study = np.array([v[1] for v in rows])
    scores = {
        "fitted": evaluate([all_rows]),
        "held_group": evaluate([bins == k for k in range(5)]),
        "held_study": evaluate([study == k for k in sorted(set(study))]),
    }
    return len(names) - 1, scores


def earlier():
    _, old = roundtables_regression.expand()
    last = load(roundtables_service.target("candidate"))["results"]
    return {key: old[name] + last[name]["actions"] for key, name in policy.VARIANTS.items()}


def replay(rows, values, history, arms, trace, measured, mode, *, exact):
    profile = policy.GAPS[mode]
    receipts = arms[mode]
    flags = trace[mode]
    require(len(flags) == len(rows) and len(receipts) == len(history), "missing decisions")
    acts = [list(actions) for _, actions in receipts]
    effects = Counter()
    for row, score, flag in zip(rows, values, flags, strict=True):
        (i, j), _, _, g, _, _, reason, vector = row
        item = premise_map.Profile(vector, reason, ())
        require(flag in ".ah", "unknown eligibility")
        if flag == ".":
            continue
        prior = acts[i][j]
        require((prior == 1) == (flag == "a"), "unequal precedent")
        kind = "appeal" if flag == "a" else "further"
        if policy.decide(item, kind, profile, score):
            effects[kind + "_" + g] += 1
            acts[i][j] = 2 if flag == "a" else 1
    if exact:
        for i, ((status, code), (source, _), actual) in enumerate(
            zip(measured[mode], receipts, acts, strict=True)
        ):
            require(
                status == source and actual == code, "policy reconstruction changed at " + str(i)
            )
    ledger = [r | {"candidate": a} for r, a in zip(history, acts, strict=True)]
    groups = {}
    failed = []
    for key in regression.PANELS:
        panel, _, single = key.partition("_")
        group = [
            r for r in ledger if r["panel"] == panel and (not single or len(r["previous"]) == 1)
        ]
        candidate = summary(group, "candidate")
        checks = gate(candidate, summary(group, "previous"), summary(group, "original"))
        errors = [k for k, v in checks.items() if not v]
        if errors:
            failed.append([key, errors])
        groups[key] = candidate
    return dict(
        aggregate=summary(ledger, "candidate"), failed=failed, panels=groups, changes=effects
    )


def build():
    rows = features.restore()
    width, estimates = model(rows)
    # All outcomes and eligibility are consulted only after refitting.
    history, measured = regression.expand()
    trace = load(features.TRACES)
    require(trace["history"] == sha(regression.DATA.read_bytes()), "changed service")
    eligible = trace["experiments"]
    known = [k for k, r in enumerate(rows) if r[3] != "U"]
    data = [rows[k] for k in known]
    arms = earlier()
    result = {}
    for basis, values in estimates.items():
        result[basis] = dict(
            auc=auc(data, [values[i] for i in known]),
            decisions={
                mode: replay(
                    rows, values, history, arms, eligible, measured, mode, exact=basis == "fitted"
                )
                for mode in regression.ARMS
            },
        )
    return dict(
        training=len(known),
        columns=width,
        recipe=list(RECIPE),
        scores=result,
        eligibility={k: Counter(v) for k, v in eligible.items()},
        path=sha(features.TRACES.read_bytes()),
        input=sha(features.DATA.read_bytes()),
        service=trace["history"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    table = build()
    if args.capture:
        save(OUT, table)
    require(table == load(OUT), "different historical predictions")
    print(table["training"], table["columns"])
    for tag, item in table["scores"].items():
        print(tag, item["auc"], [s["failed"] for s in item["decisions"].values()])
