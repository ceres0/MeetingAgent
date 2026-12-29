"""Fit two independent operating points on anonymous data, never on the new roster."""

import argparse
from collections import Counter
from pathlib import Path
from pprint import pformat

from meeting_agent.studio import assertion_router
from meeting_agent.studio import predicate_review as policy
from scripts.public_eval import anchor_fit as fit
from scripts.public_eval import scope_features as features
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RECIPES = {"RETAIN": (4.0, 3, 60, 0.16, 2.5), "CHECK": (2.0, 3, 85, 0.145, 2.2)}
BOUNDS = dict(zip(policy.MODES, (26, 18, 10), strict=True))
FOLDS = ("grouped", "transfer")
LEVELS = (
    0.55,
    0.65,
    0.75,
    0.85,
    1.0,
    1.1,
    1.2,
    1.3,
    1.4,
    1.5,
    1.6,
    1.7,
    1.8,
    1.9,
    2.0,
    2.1,
    2.2,
    2.3,
    2.4,
    2.5,
    2.6,
    2.8,
    3.0,
    3.2,
    3.5,
    3.8,
    4.0,
    4.5,
    20.0,
)
RELEASE = -0.5
OUT = PUBLIC / "scope-fit.json"
SOURCE = Path(policy.__file__).with_name("predicate_weights.py")


def fit_model(data, job):
    import numpy as np

    names, x, y, w = fit.features_for(data)
    if job == "CHECK":
        w *= np.array(
            [2.7 if q[4] in ("主体", "暗因") else 1.4 if q[3] in "TC" else 1.0 for q in data]
        )
    recipe = RECIPES[job]
    panel = np.array([r[1] for r in data])
    group = np.array([r[2] % 5 for r in data])

    def estimate(used):
        beta = fit.logit(x[used], y[used], w[used], recipe[0])
        linear = {
            k: round(float(v), 6) for k, v in zip(names, beta, strict=True) if abs(v) >= 0.0000005
        }
        bins = fit.thresholds(names, x[used])
        tree = fit.boost(np.ones(used.sum(), bool), y[used], w[used], bins, recipe)
        return linear, tree

    full = np.ones(len(data), bool)
    model = estimate(full)

    def forecast(sets, *, final=False):
        scores = [None] * len(data)
        for mask in sets:
            held = model if final else estimate(~mask)
            for i in np.flatnonzero(mask):
                require(scores[i] is None, "overlapping folds")
                a, b = assertion_router.evaluate(data[i][-1], *held)
                scores[i] = 0.75 * b + 0.25 * a
        require(None not in scores, "incomplete prediction")
        return scores

    values = dict(
        final=forecast([full], final=True),
        grouped=forecast([group == j for j in range(5)]),
        transfer=forecast([panel == p for p in sorted(set(panel))]),
    )
    return model, values, len(names) - 1


def changes(rows):
    records = Counter("correct" if r[3] in "AP" else "risk" for r in rows)
    return dict(
        risk=records["risk"],
        correct=records["correct"],
        actor=sum(r[4] == "主体" for r in rows),
        implicit=sum(r[4] == "暗因" for r in rows),
    )


def value(m):
    return m["risk"] + 3 * m["actor"] + 5 * m["implicit"] - 3 * m["correct"]


def optimize(table, budget):
    # Rows have exactly one route. Each cell accounts for the two
    # validation schemes separately, before any recovery is subtracted.
    frontier = {(0, 0): (0, ())}
    for route in policy.FAMILIES:
        next_layer = {}
        for level, folds in zip(LEVELS, table[route], strict=True):
            if folds["final"]["correct"]:
                continue
            a, b = (folds[k] for k in FOLDS)
            gain = 2 * min(value(a), value(b)) + value(a) + value(b)
            for (u, v), (prior, picks) in frontier.items():
                key = (u + a["correct"], v + b["correct"])
                if max(key) > budget:
                    continue
                option = prior + gain, (*picks, level)
                if key not in next_layer or option > next_layer[key]:
                    next_layer[key] = option
        require(next_layer, "no feasible operating point")
        frontier = next_layer
    key = max(frontier, key=lambda x: (frontier[x][0], -sum(x), frontier[x][1]))
    return dict(zip(policy.FAMILIES, frontier[key][1], strict=True))


def allocate(data, forecasts):
    eligible = [(i, r, policy.route(r[-1], r[-2])) for i, r in enumerate(data) if not r[6]]
    table = {}
    for route in policy.FAMILIES:
        group = [(i, r) for i, r, name in eligible if name == route and not r[7]]
        table[route] = [
            {k: changes([r for i, r in group if z[i] >= t]) for k, z in forecasts.items()}
            for t in LEVELS
        ]
    previous = dict.fromkeys(policy.FAMILIES, 0.0)
    chosen = {}
    for mode, budget in BOUNDS.items():
        thresholds = optimize(table, budget)
        cuts = {k: max(earlier, thresholds[k]) for k, earlier in previous.items()}
        chosen[mode] = previous = cuts
    settings = chosen | {
        "fixed2": dict.fromkeys(policy.FAMILIES, 2.0),
        "fixed25": dict.fromkeys(policy.FAMILIES, 2.5),
    }
    results = {}
    for mode, limits in settings.items():
        results[mode] = {}
        for name, values in forecasts.items():
            rows = [r for j, r, k in eligible if r[7] or (k and values[j] >= limits[k])]
            results[mode][name] = changes(rows) | {
                "panels": {
                    p: changes([r for r in rows if r[1] == p]) for p in features.history.PAST
                }
            }
    return chosen, results


def calculate(table):
    data = features.validate(table)
    model = {}
    stats = {}
    for job in RECIPES:
        model[job], scores, names = fit_model(data, job)
        if job == "CHECK":
            model["CUTS"], stats["checks"] = allocate(data, scores)
        else:
            stats["reconsider"] = {
                k: {
                    "score_only": changes(
                        [r for i, r in enumerate(data) if r[6] and z[i] < RELEASE]
                    ),
                    "after_scope": changes(
                        [r for i, r in enumerate(data) if r[8] and z[i] < RELEASE]
                    ),
                }
                for k, z in scores.items()
            }
    model["RELEASE"] = RELEASE
    evidence = dict(
        training=sha(features.DATA.read_bytes()),
        n=len(data),
        columns=names,
        recipes={k: list(v) for k, v in RECIPES.items()},
        caps=BOUNDS,
        levels=list(LEVELS),
        cuts=model["CUTS"],
        release=RELEASE,
        **stats,
    )
    code = '"""Generated from the eight historical samples by scripts.public_eval.scope_fit."""\n\n'
    code += (
        "\n".join(k + " = " + pformat(v, width=98, sort_dicts=True) for k, v in model.items())
        + "\n"
    )
    return code, evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    record = parser.parse_args().record
    code, data = calculate(load(features.DATA))
    if record:
        if not SOURCE.exists():
            with SOURCE.open("x") as stream:
                stream.write(code)
        save(OUT, data)
    require(code == SOURCE.read_text() and data == load(OUT), "changed decision parameters")
    print("scope", data["n"], data["columns"], data["cuts"])
