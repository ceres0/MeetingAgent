"""Independent local views, calibrated on closed meetings only.

Structure can decline a statistical escalation before the more expensive
word alignment. The second score may veto the first. Neither can overturn a
hard contradiction. Diagnostics use data excluded from each fitted model.
"""

import argparse
from pathlib import Path
from pprint import pformat
from unittest.mock import patch

from meeting_agent.studio import assertion_router as scoring
from scripts.public_eval import anchor_fit as train
from scripts.public_eval import round_fit as allocation
from scripts.public_eval import turns_features as features
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUTPUT = PUBLIC / "turns-fit.json"
TARGET = Path(scoring.__file__).with_name("chain_weights.py")
MODES = ("linked", "guarded", "sparse")
LIMITS = ((28, 7), (13, 4), (4, 2))
RECIPE = (2.0, 4, 86, 0.13, 2.0)
VIEWS = ("CHAIN", "CLAUSES")


def view(key, name):
    if key == "CHAIN":
        return name == "offset" or name.startswith(("chain_", "flag_"))
    require(key == "CLAUSES", "unknown detector")
    return not name.startswith("chain_")


def model(data, key):
    import numpy as np

    names, x, y, _ = train.features_for(data)
    take = [i for i, name in enumerate(names) if view(key, name)]
    names = [names[i] for i in take]
    x = x[:, take]
    # Only primary grades and subtypes affect training. No reader's second
    # vote, publisher, person, source URL, prompt or batch is an input.
    w = np.asarray(
        [(1.6 if r[4] in ("主体", "暗因") else 1.0) * (0.92 if r[6] else 1.0) for r in data]
    )

    def build(used):
        beta = train.logit(x[used], y[used], w[used], RECIPE[0])
        linear = {
            n: round(float(v), 6) for n, v in zip(names, beta, strict=True) if abs(v) >= 0.0000005
        }
        bins = train.thresholds(names, x[used])
        trees = train.boost(np.ones(used.sum(), bool), y[used], w[used], bins, RECIPE)
        return linear, trees

    full = np.ones(len(data), bool)
    final = build(full)

    def predict(masks):
        scores = [None] * len(x)
        for mask in masks:
            fitted = final if mask.all() else build(~mask)
            for i in np.flatnonzero(mask):
                require(scores[i] is None, "fold overlap")
                a, b = scoring.evaluate(data[i][-1], *fitted)
                scores[i] = 0.24 * a + 0.76 * b
        require(None not in scores, "missing evaluation")
        return scores

    group = np.array([r[2] % 5 for r in data])
    batch = np.array([r[1] for r in data])
    return (
        final,
        {
            "final": predict([full]),
            "grouped": predict([group == j for j in range(5)]),
            "transfer": predict([batch == p for p in sorted(set(batch))]),
        },
        len(names) - 1,
    )


def ranking(data, values):
    """Compare observable and blocked subsets at the same false removal count."""
    profiles = {}
    for fold, scores in values.items():
        if fold == "final":
            continue
        stats = {}
        for key, held in (("visible", False), ("held", True)):
            group = [(z, r) for z, r in zip(scores, data, strict=True) if r[6] == held]
            good = sorted((z for z, r in group if r[3] in "AP"), reverse=True)
            bad = [z for z, r in group if r[3] not in "AP"]
            stats[key] = {
                "n": len(group),
                "auc": round(
                    sum((a > b) + 0.5 * (a == b) for a in bad for b in good)
                    / (len(good) * len(bad)),
                    5,
                ),
            }
            if not held:
                scope = [
                    (v, r) for v, r in group if not r[7] and allocation.policy.route(r[-1], r[-2])
                ]
                false = sorted((v for v, r in scope if r[3] in "AP"), reverse=True)
                stats["low_false"] = {
                    str(count): allocation.reference.changes(
                        [r for v, r in scope if v > false[count]]
                    )
                    for count in (0, 5, 10, 15, 20, 25, 30, 40)
                }
        profiles[fold] = stats
    return profiles


def calibrate(data, scores):
    paired = {
        k: [min(a, b) for a, b in zip(scores["CHAIN"][k], scores["CLAUSES"][k], strict=True)]
        for k in scores["CHAIN"]
    }
    with patch.multiple(allocation, MODES=MODES, LIMITS=LIMITS):
        bounds, report = allocation.calculate(data, paired)
    return bounds, report, {k: ranking(data, v) for k, v in (scores | {"paired": paired}).items()}


def build():
    data = features.restore()
    sizes = {}
    weights = {}
    scores = {}
    for key in VIEWS:
        weights[key], scores[key], sizes[key] = model(data, key)
        print("refit", key, sizes[key], flush=True)
    weights["CUTS"], report, order = calibrate(data, scores)
    info = dict(
        input=sha(features.DATA.read_bytes()),
        training=len(data),
        columns=sizes,
        recipe=list(RECIPE),
        limits=[list(z) for z in LIMITS],
        levels=list(allocation.reference.LEVELS),
        changes=report,
        ranking=order,
        cuts=weights["CUTS"],
    )
    header = '"""Generated by scripts.public_eval.turns_fit from the first ten closed studies."""'
    source = (
        "\n\n".join(
            [
                header,
                *(k + " = " + pformat(v, width=96, sort_dicts=True) for k, v in weights.items()),
            ]
        )
        + "\n"
    )
    return info, source


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    result, source = build()
    if args.capture:
        if not TARGET.exists():
            with TARGET.open("x") as f:
                f.write(source)
        save(OUTPUT, result)
    require(source == TARGET.read_text() and result == load(OUTPUT), "different fit")
    print("verified", result["training"], result["cuts"])
