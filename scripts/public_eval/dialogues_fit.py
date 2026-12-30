"""Refit the local evidence probe. Compare thresholds on already exposed development data."""

import argparse
import ast
from pathlib import Path
from pprint import pformat

from meeting_agent.studio import topic_router as policy
from scripts.public_eval import anchor_fit
from scripts.public_eval import dialogues_observations as features
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RECIPE = (4.0, 3, 38, 0.16, 3.0)
OUT = PUBLIC / "dialogues-fit.json"
MODULE = Path(policy.__file__).with_name("topic_weights.py")


def models(rows):
    import numpy as np

    names, x, y, _ = anchor_fit.features_for(rows)
    weights = np.asarray([1.70 if r[4] in ("暗因", "主体") else 1.0 for r in rows])

    # No label from the second reader is used to choose weights or cutoffs.
    def fit(use):
        beta = anchor_fit.logit(x[use], y[use], weights[use], RECIPE[0])
        linear = {
            n: round(float(v), 6) for n, v in zip(names, beta, strict=True) if abs(v) >= 0.0000005
        }
        bins = anchor_fit.thresholds(names, x[use])
        tree = anchor_fit.boost(np.ones(use.sum(), bool), y[use], weights[use], bins, RECIPE)
        return linear, tree

    live = np.asarray([r[6] != 1 for r in rows])
    fitted = fit(live)

    def run(parts):
        values = [None] * len(rows)
        for part in parts:
            train = fitted if part.all() else fit(live & ~part)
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


def observations(rows, values):
    # Only evaluate prior survivors. No source text, roster, panel or generator
    # identifier becomes an input to the model.
    live = [(r, v) for r, v in zip(rows, values, strict=True) if r[6] != 1]
    a = [v for r, v in live if r[3] in "AP"]
    b = [v for r, v in live if r[3] not in "AP"]
    auc = round(sum((i > j) + 0.5 * (i == j) for i in b for j in a) / (len(a) * len(b)), 5)
    by_cut = {
        str(cut): anchor_fit.metric([r for r, v in live if r[7] != 1 and v >= cut])
        for cut in (1.0, 1.25, 1.5, 1.75, 2.0)
    }
    conditional = anchor_fit.metric(
        [
            r
            for r, v in live
            if r[7] != 1 and (bar := policy.threshold(r[8], r[-1])) is not None and v >= bar
        ]
    )
    return dict(auc=auc, prior_visible=len(live), score_only=by_cut, conditional=conditional)


def build():
    rows = features.restore()
    model, scores, n = models(rows)
    outcomes = {k: observations(rows, v) for k, v in scores.items()}
    note = (
        '"""Generated from anonymous evidence measurements by scripts.public_eval.dialogues_fit."""'
    )
    source = note + "\n\nPARAMETERS = " + pformat(model, width=96, sort_dicts=True) + "\n"
    return dict(
        input=sha(features.DATA.read_bytes()),
        eligible=sum(r[6] != 1 for r in rows),
        readable=len(rows),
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
    require(
        metrics == load(OUT)
        and ast.literal_eval(ast.parse(MODULE.read_text()).body[1].value)
        == ast.literal_eval(ast.parse(source).body[1].value),
        "different fitted alignment",
    )
    print(metrics["eligible"], metrics["columns"], metrics["scores"]["held_study"])
