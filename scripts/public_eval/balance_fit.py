"""Offline choice of five operating points subject to two mistake budgets.

Meeting folds and whole-study transfer are development diagnostics. The
frozen first replies of the next study are the independent test.
"""

import argparse
from collections import Counter
from pprint import pformat

from meeting_agent.studio import assertion_router
from meeting_agent.studio import support_policy as policy
from scripts.public_eval import anchor_fit as fit
from scripts.public_eval import balance_features as features
from scripts.public_eval import balance_history as hist
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

SOURCE = ROOT / "src/meeting_agent/studio/support_weights.py"
OUT = PUBLIC / "balance-fit.json"
RECIPE = (2.0, 3, 60, 0.16, 2.5)
COST = {"adaptive": 10, "prudent": 5, "precise": 2}
CUTS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.5, 4.0, 20.0)
FOLDS = ("grouped", "transfer")


def train(data):
    import numpy as np

    names, x, y, w = fit.features_for([r[:-1] for r in data])
    panel = np.array([r[1] for r in data])
    group = np.array([r[2] % 5 for r in data])

    def estimate(used):
        # Filter first, then derive candidate split masks from the training
        # fold alone. Keep the same fixed vocabulary of numeric inputs.
        values = fit.logit(x[used], y[used], w[used], RECIPE[0])
        beta = {
            k: round(float(v), 6) for k, v in zip(names, values, strict=True) if abs(v) >= 0.0000005
        }
        bins = fit.thresholds(names, x[used])
        trees = fit.boost(np.ones(used.sum(), dtype=bool), y[used], w[used], bins, RECIPE)
        return beta, trees

    def predict(splits, *, full=False):
        predictions = [None] * len(data)
        for mask in splits:
            weights = model if full else estimate(~mask)
            for i in np.flatnonzero(mask):
                require(predictions[i] is None, "duplicate fold")
                predictions[i] = assertion_router.evaluate(data[i][-2], *weights)
        require(None not in predictions, "lost a training row")
        return predictions

    all_rows = np.ones(len(data), dtype=bool)
    model = estimate(all_rows)
    forecasts = dict(
        final=predict([all_rows], full=True),
        grouped=predict([group == n for n in range(5)]),
        transfer=predict([panel == name for name in hist.PAST]),
    )
    return model, forecasts, len(names) - 1


def utility(m):
    # Reward catching both target classes. Keep the trade-off in the
    # development problem, not in the definitions of the final metrics.
    return m["new"] + m["owners"] + m["causes"] + 3 * (m["entity"] + m["implied"]) - 4 * m["wrong"]


def study(data, forecasts):
    scores = {k: list(map(policy.score, v)) for k, v in forecasts.items()}
    kind = [policy.route(r[-2], r[-1]) if not r[6] else None for r in data]

    def inspect(channel, threshold):
        return {
            k: fit.metric(
                [r for j, r in enumerate(data) if kind[j] == channel and values[j] >= threshold]
            )
            for k, values in scores.items()
        }

    stats = {family: [inspect(family, t) for t in CUTS] for family in policy.CHANNELS}

    def optimize(limit, lower):
        # Each cell tracks wrong extra stops in both validation schemes.
        table = {(0, 0): (0, ())}
        for family in policy.CHANNELS:
            next_table = {}
            for cut, result in zip(CUTS, stats[family], strict=True):
                if cut < lower or result["final"]["wrong"]:
                    continue
                partial = [result[x] for x in FOLDS]
                metric = [utility(m) for m in partial]
                value = 2 * min(metric) + sum(metric)
                for (u, v), (total, plan) in table.items():
                    key = u + partial[0]["wrong"], v + partial[1]["wrong"]
                    if max(key) > limit:
                        continue
                    choice = (total + value, (*plan, cut))
                    if key not in next_table or choice > next_table[key]:
                        next_table[key] = choice
            table = next_table
        require(table, "no feasible solution")
        best = max(table, key=lambda key: (table[key][0], -sum(key), table[key][1]))
        return dict(zip(policy.CHANNELS, table[best][1], strict=True))

    def measure(cuts, split, *, fixed=False, baseline=False):
        stops = []
        releases = []
        for i, r in enumerate(data):
            s = scores[split][i]
            if r[6]:
                if s < 0:
                    releases.append(r)
                continue
            if baseline:
                stop = forecasts[split][i][1] >= 2.0
            elif fixed:
                stop = bool(kind[i]) and s >= cuts
            else:
                stop = bool(kind[i]) and s >= cuts[kind[i]]
            if stop:
                stops.append(r)
        return dict(
            additional=fit.metric(stops),
            released=fit.metric(releases),
            groups={p: fit.metric([r for r in stops if r[1] == p]) for p in hist.PAST},
        )

    chosen = {mode: optimize(limit, 0.5) for mode, limit in COST.items()}
    # Tighter variants cannot override a more conservative choice in a single channel.
    for before, after in zip(policy.MODES, policy.MODES[1:], strict=False):
        chosen[after] = {k: max(chosen[before][k], chosen[after][k]) for k in policy.CHANNELS}
    results = {k: {fold: measure(cuts, fold) for fold in scores} for k, cuts in chosen.items()}
    for k, level in (("fixed", 2.0), ("fixed_high", 2.5), ("raw", None)):
        results[k] = {
            fold: measure(level, fold, fixed=level is not None, baseline=level is None)
            for fold in scores
        }
    return chosen, dict(selected=chosen, alternatives=results, search=stats)


def calculate(table):
    rows = features.validate(table)
    data = [r for r in rows if not r[7]]
    model, forecasts, names = train(data)
    cuts, stats = study(data, forecasts)
    frozen = {"LINEAR": model[0], "FOREST": tuple(model[1]), "CUTS": cuts}
    evidence = dict(
        measurements=sha(features.DATA.read_bytes()),
        rows=len(data),
        columns=names,
        recipe=list(RECIPE),
        caps=COST,
        thresholds=list(CUTS),
        uncapped_proofs=dict(Counter(r[3] for r in rows if r[7])),
        **stats,
    )
    source = (
        '"""Fitted from historical, anonymized measurements by scripts.public_eval.balance_fit."""\n\n'
        + "\n".join(k + " = " + pformat(v, width=98, sort_dicts=True) for k, v in frozen.items())
        + "\n"
    )
    return source, evidence


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--record", action="store_true")
    arg = p.parse_args()
    source, values = calculate(load(features.DATA))
    if arg.record:
        save(OUT, values)
        if not SOURCE.exists():
            with SOURCE.open("x") as stream:
                stream.write(source)
    require(load(OUT) == values and SOURCE.read_text() == source, "changed parameters")
    for name, modes in values["alternatives"].items():
        print(
            name,
            *[
                (k, arm["additional"]["new"], arm["additional"]["wrong"])
                for k, arm in modes.items()
            ],
        )
    print("selected", values["selected"])
