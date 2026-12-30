"""Refit the local evidence probe. Test the value of escalation on closed recordings."""

import argparse
from collections import Counter
from pathlib import Path
from pprint import pformat

from meeting_agent.studio import probe_policy as policy
from scripts.public_eval import anchor_fit, summit_reference
from scripts.public_eval import summit_observations as features
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RECIPE = (2.0, 3, 48, 0.18, 2.0)
OUT = PUBLIC / "summit-fit.json"
MODULE = Path(policy.__file__).with_name("probe_weights.py")


def models(rows):
    import numpy as np

    names, x, y, _ = anchor_fit.features_for(rows)
    weights = np.asarray([1.60 if r[4] in ("暗因", "主体") else 1.0 for r in rows])

    # No label from the second reader is used to choose weights or cutoffs.
    def fit(use):
        beta = anchor_fit.logit(x[use], y[use], weights[use], RECIPE[0])
        linear = {
            n: round(float(v), 6) for n, v in zip(names, beta, strict=True) if abs(v) >= 0.0000005
        }
        bins = anchor_fit.thresholds(names, x[use])
        tree = anchor_fit.boost(np.ones(use.sum(), bool), y[use], weights[use], bins, RECIPE)
        return linear, tree

    fitted = fit(np.ones(len(rows), bool))

    def run(parts):
        values = [None] * len(rows)
        for part in parts:
            train = fitted if part.all() else fit(~part)
            for i in np.flatnonzero(part):
                require(values[i] is None, "fold overlap")
                values[i] = policy.margin(rows[i][-1], train)
        require(None not in values, "missing row")
        return values

    batch = np.asarray([r[1] for r in rows])
    groups = np.asarray([r[2] % 5 for r in rows])
    scores = {
        "fitted": run([np.ones(len(rows), bool)]),
        "held_group": run([groups == i for i in range(5)]),
        "held_study": run([batch == k for k in sorted(set(batch))]),
    }
    return fitted, scores, len(names) - 1


def observations(rows, values, ranks):
    a = [v for v, r in zip(values, rows, strict=True) if r[3] in "AP"]
    b = [v for v, r in zip(values, rows, strict=True) if r[3] not in "AP"]
    auc = round(sum((i > j) + 0.5 * (i == j) for i in b for j in a) / (len(a) * len(b)), 5)
    hits = {
        k: []
        for k in ("alone", "fixed_reduction", "conditioned", "uncertain_only", "unconditional_skip")
    }
    paths = Counter()
    for r, score, info in zip(rows, values, ranks, strict=True):
        if r[7] != 1 and score >= 1.75:
            hits["alone"].append(r)
        if not info:
            continue
        kind, base, reference = info
        paths["ranked"] += 1
        if score < -1.5:
            paths["provisional_skip"] += 1
            if reference >= base - 0.35:
                hits["unconditional_skip"].append(r)
        if reference >= base:
            continue
        if reference >= max(0.5, base - 0.5):
            hits["fixed_reduction"].append(r)
        if not policy.applicable(kind):
            continue
        if policy.needed(reference, base, 0.35):
            paths["need_probe"] += 1
        change = policy.adjustment(r[-1], score)
        if reference >= max(policy.LOWEST, base - change):
            require(policy.needed(reference, base, 0.35), "missed threshold")
            hits["conditioned"].append(r)
        if reference >= base - 0.35 and r[-1].get("max_edge_debt", 0) >= 0.09 and score >= 0.75:
            hits["uncertain_only"].append(r)

    return dict(auc=auc, counts=paths, changes={k: anchor_fit.metric(v) for k, v in hits.items()})


def build():
    rows = features.restore()
    ranks = summit_reference.read(rows)
    model, scores, n = models(rows)
    outcomes = {k: observations(rows, v, ranks) for k, v in scores.items()}
    note = '"""Generated from anonymous evidence measurements by scripts.public_eval.summit_fit."""'
    source = note + "\n\nPARAMETERS = " + pformat(model, width=96, sort_dicts=True) + "\n"
    return dict(
        input=sha(features.DATA.read_bytes()),
        reference=sha(summit_reference.OUT.read_bytes()),
        training=len(rows),
        columns=n,
        recipe=list(RECIPE),
        scores=outcomes,
    ), source


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    metrics, source = build()
    if args.capture:
        if not MODULE.exists():
            with MODULE.open("x") as f:
                f.write(source)
        save(OUT, metrics)
    require(metrics == load(OUT) and source == MODULE.read_text(), "different fitted probes")
    print(metrics["training"], metrics["columns"], metrics["scores"]["held_study"])
