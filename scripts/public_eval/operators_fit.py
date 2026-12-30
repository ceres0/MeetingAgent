"""Refit the supplemental model without using future claims, panels or actions.

Every held-out score is inserted only at positions reached by that model.
A complete fitted replay has to agree with the service on every action,
including advisory and missing-answer codes. The non-model actions are
kept at their measured values. Refits isolate this one layer.
"""

import argparse
from collections import Counter
from math import isfinite

from meeting_agent.studio import assertion_router, dispute_weights
from meeting_agent.studio import dispute_review as policy
from scripts.public_eval import (
    anchor_fit,
    briefings_regression,
    briefings_service,
)
from scripts.public_eval import (
    operators_features as features,
)
from scripts.public_eval import (
    operators_regression as regression,
)
from scripts.public_eval.anchor_regression import gate
from scripts.public_eval.clause_regression import summary
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.roundtables_fit import auc
from scripts.public_eval.semantic_runner import save

RECIPE = (5.0, 1.25)
OUT = PUBLIC / "operators-fit.json"


def model(rows):
    import numpy as np

    names, x, y, _ = anchor_fit.features_for(rows)
    known = np.array([r[3] != "U" for r in rows])
    weights = np.array([RECIPE[1] if r[4] in ("主体", "暗因") else 1.0 for r in rows])

    def train(allowed):
        index = allowed & known
        z, w, t = x[index], weights[index], y[index]
        beta = anchor_fit.logit(z, t, w, RECIPE[0])
        linear = {
            name: round(float(v), 6)
            for name, v in zip(names, beta, strict=True)
            if abs(v) >= 0.0000005
        }
        return linear

    all_rows = np.ones(len(rows), bool)
    expected = train(all_rows)
    require(expected == dispute_weights.EVIDENCE, "different local coefficients")

    def evaluate(subsets):
        values = [None] * len(rows)
        for holdout in subsets:
            parameters = expected if holdout.all() else train(~holdout)
            for i in np.flatnonzero(holdout):
                require(values[i] is None, "overlap")
                a, _ = assertion_router.evaluate(rows[i][-1], parameters, ())
                values[i] = round(a, 6)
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
    _, old = briefings_regression.expand()
    last = load(briefings_service.target("candidate"))["results"]
    return {key: old[name] + last[name]["actions"] for key, name in policy.PREVIOUS.items()}


def replay(rows, values, history, arms, trace, measured, mode, *, exact):
    profile = policy.LEVELS[mode]
    receipts = arms[mode]
    flags = trace[mode]
    require(len(flags) == len(rows) and len(receipts) == len(history), "missing decisions")
    acts = [list(actions) for _, actions in receipts]
    effects = Counter()
    choices = {v: k for k, v in features.CODES.items()}
    for row, score, flag in zip(rows, values, flags, strict=True):
        (i, j), _, _, g, _, _, _, vector = row
        prior = acts[i][j]
        actual = measured[mode][i][1][j]
        if flag == ".":
            # Role and intent disputes enter earlier and use no new
            # score. Require their entire footprint and preserve it.
            require(
                prior == actual or (prior != 1 and actual in (1, 2)),
                "untraced recovery at " + str(i),
            )
            if actual != prior:
                effects[("held_" if actual == 1 else "warning_") + g] += 1
            acts[i][j] = actual
            continue
        require(flag in choices and prior == 1, "unexpected reconsideration at " + str(i))
        item = policy.Review(choices[flag], vector, ())
        if policy.decision(item, profile, score):
            require(policy.needed(item, profile), "unsafe score shortcut")
            effects["recovered_" + g] += 1
            acts[i][j] = 2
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
