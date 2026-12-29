"""Fit an interpretable two-view gate to anonymous prior evidence. NumPy is training-only."""

import argparse
from collections import Counter
from pprint import pformat

from meeting_agent.studio import assertion_router as policy
from scripts.public_eval import anchor_features as features
from scripts.public_eval import anchor_history as history
from scripts.public_eval.clause_fit import logit
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TARGET = ROOT / "src/meeting_agent/studio/assertion_weights.py"
METRICS = PUBLIC / "anchor-fit.json"
MODELS = ("linear", "trees", "joint")
ROUTES = ("owner", "edge", "assumption", "gap")
# Trade off errors separately for the four evidence checks. No speaker,
# generator, industry or archive-specific threshold can be learned.
LEVELS = (1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.5, 4.0)
RECIPES = ((2.0, 3, 50, 0.15, 1.0), (2.0, 3, 70, 0.18, 3.0), (6.0, 2, 90, 0.15, 1.5))


def features_for(data):
    import numpy as np

    columns = sorted({k for row in data for k in row[-1]})
    x = np.array([[1.0, *[r[-1].get(k, 0.0) for k in columns]] for r in data])
    y = np.asarray([float(r[3] not in "AP") for r in data])
    weight = np.asarray([1.0 if r[5] == ("A" if r[3] in "AP" else "R") else 0.65 for r in data])
    return ["offset", *columns], x, y, weight


def thresholds(names, x):
    """Fixed bins. No fold sees the distribution of its validation rows."""
    import numpy as np

    keys = []
    choices = []
    for i, name in enumerate(names[1:], 1):
        previous = None
        for cut in (1e-6, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
            mask = x[:, i] >= cut
            if not mask.any() or (previous is not None and np.array_equal(previous, mask)):
                continue
            keys.append((name, cut))
            choices.append(mask)
            previous = mask
    return keys, np.array(choices, dtype=float)


def boost(mask, y, w, bins, recipe):
    """Shallow trees with Newton steps, deterministic ties and rounded leaves."""
    import numpy as np

    _, depth, rounds, rate, reg = recipe
    keys, split = bins
    prediction = np.zeros(len(mask))
    result = []
    for _ in range(rounds):
        p = 1 / (1 + np.exp(-prediction))
        error = w * mask * (y - p)
        curvature = w * mask * p * (1 - p)

        def grow(group, remaining, error=error, curvature=curvature):
            mass = curvature[group].sum()
            delta = error[group].sum()
            n = (mask & group).sum()

            def score():
                value = round(float(rate * delta / (reg + mass)), 6)
                prediction[group] += value
                return value

            if not remaining or mass < 3 or n < 16:
                return score()
            left, weight, count = (
                split @ np.array([error * group, curvature * group, mask & group], dtype=float).T
            ).T
            gain = (
                left**2 / (reg + weight)
                + (delta - left) ** 2 / (reg + mass - weight)
                - delta**2 / (reg + mass)
            )
            gain[(count < 8) | (count > n - 8)] = -1
            gain = np.round(gain, 8)
            best = int(gain.argmax())
            if gain[best] < 0.002:
                return score()
            hits = split[best].astype(bool)
            return (
                *keys[best],
                grow(group & hits, remaining - 1),
                grow(group & ~hits, remaining - 1),
            )

        result.append(grow(np.ones(len(mask), bool), depth))
    return result


def models(data, recipe, matrix, bins):
    import numpy as np

    names, x, y, w = matrix
    group = np.array([r[2] % 5 for r in data])
    panel = np.array([r[1] for r in data])

    def train(selected):
        values = logit(x[selected], y[selected], w[selected], recipe[0])
        linear = {
            k: round(float(v), 6) for k, v in zip(names, values, strict=True) if abs(v) >= 0.0000005
        }
        trees = boost(selected, y, w, bins, recipe)
        return linear, trees

    def evaluate(tests):
        results = [None] * len(data)
        for test in tests:
            beta, trees = train(~test)
            for i in np.flatnonzero(test):
                require(results[i] is None, "overlapping fit groups")
                results[i] = policy.evaluate(data[i][-1], beta, trees)
        require(None not in results, "incomplete held-out data")
        return results

    full = train(np.full(len(data), True))
    return full, dict(
        final=[policy.evaluate(r[-1], *full) for r in data],
        grouped=evaluate([group == j for j in range(5)]),
        transfer=evaluate([panel == name for name in history.PAST]),
    )


def metric(rows):
    result = Counter(r[3] for r in rows)
    bad = result["A"] + result["P"]
    return dict(
        new=len(rows) - bad,
        wrong=bad,
        owners=result["T"],
        causes=result["C"],
        entity=sum(r[4] == "主体" for r in rows),
        implied=sum(r[4] == "暗因" for r in rows),
    )


def take(data, values, model, cut):
    picked = []
    for row, margins in zip(data, values, strict=True):
        if row[6]:
            continue
        score = policy.combine(*margins, model)
        if row[7] or policy.decision(row[-1], score, cut) == "withhold":
            picked.append(row)
    return picked


def summary(data, records, model, cut):
    report = {}
    for fold, scores in records.items():
        pool = take(data, scores, model, cut)
        report[fold] = metric(pool) | {
            "panels": {name: metric([r for r in pool if r[1] == name]) for name in history.PAST}
        }
    return report


def score(row):
    return (
        row["new"]
        + 0.8 * (row["owners"] + row["causes"])
        + 2.0 * (row["entity"] + row["implied"])
        - 7 * row["wrong"]
    )


def choose(data, models, model):
    """Pick a per-evidence operating point using out-of-group outcomes only.
    Also require no new false stop on a refit. Historical recoveries cannot
    be 'spent' in this selection. They will be checked by the service later.
    """
    best = {}
    margins = {k: [policy.combine(*p, model) for p in v] for k, v in models.items()}
    for kind in ROUTES:
        indices = [
            i
            for i, row in enumerate(data)
            if not row[6] and not row[7] and policy.branch(row[-1]) == kind
        ]
        candidates = []
        for cut in LEVELS:
            counts = {
                k: metric(
                    [
                        data[i]
                        for i in indices
                        if policy.decision(data[i][-1], z[i], {kind: cut}) == "withhold"
                    ]
                )
                for k, z in margins.items()
            }
            cv = counts["grouped"], counts["transfer"]
            if counts["final"]["wrong"] or max(x["wrong"] for x in cv) > 6:
                continue
            value = min(score(a) for a in cv) + sum(score(a) for a in cv) * 0.25
            candidates.append((value, cut))
        best[kind] = max(candidates + [(0.0, 20.0)])[1]
    return best


def fit(data):
    matrix = features_for(data)
    bins = thresholds(matrix[0], matrix[1])
    results = []
    trained = []
    for i, recipe in enumerate(RECIPES):
        code, folds = models(data, recipe, matrix, bins)
        trained.append((code, folds))
        for model in MODELS:
            cut = choose(data, folds, model)
            report = summary(data, folds, model, cut)
            cv = [report[k] for k in ("grouped", "transfer")]
            total = min(score(r) for r in cv) + 0.25 * sum(score(r) for r in cv)
            results.append(
                {
                    "recipe": i,
                    "model": model,
                    "levels": cut,
                    "score": round(total, 3),
                    "validation": report,
                }
            )

    def key(index):
        result = results[index]
        counts = result["validation"]
        eligible = (
            not counts["final"]["wrong"]
            and max(counts[k]["wrong"] for k in ("grouped", "transfer")) <= 16
        )
        return eligible, result["score"], -index

    best = max(range(len(results)), key=key)
    require(key(best)[0], "no acceptable development model")
    live = results[best]
    (linear, forest), records = trained[live["recipe"]]
    cuts = {
        "aligned": live["levels"],
        "guarded": {k: round(v + 0.6, 3) for k, v in live["levels"].items()},
    }
    guarded = summary(data, records, live["model"], cuts["guarded"])
    if live["model"] == "linear":
        forest = []
    if live["model"] == "trees":
        linear = {}
    return {"MODEL": live["model"], "LINEAR": linear, "FOREST": tuple(forest), "CUTS": cuts}, {
        "measurements": sha(features.DATA.read_bytes()),
        "rows": len(data),
        "columns": len(matrix[0]) - 1,
        "recipes": [list(r) for r in RECIPES],
        "trials": results,
        "best": best,
        "guarded": guarded,
    }


def source(values):
    return (
        '"""Portable local gate generated by scripts.public_eval.anchor_fit."""\n\n'
        + "\n".join(k + " = " + pformat(v, width=98, sort_dicts=True) for k, v in values.items())
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    code, report = fit(features.validate(load(features.DATA)))
    text = source(code)
    if args.record:
        save(METRICS, report)
        if not TARGET.exists():
            with TARGET.open("x") as f:
                f.write(text)
    require(TARGET.read_text() == text and load(METRICS) == report, "different fitted decision")
    print(
        "verified", report["rows"], report["columns"], report["best"], code["MODEL"], code["CUTS"]
    )
