"""Development-only model fitting with document-grouped cross-validation. Temporal replay stays separate."""

import json
import math
from collections import Counter
from statistics import median

from meeting_agent.studio.spoken_work import _later_change
from scripts.public_eval.commitment_eval import DEST, cases, material, sources
from scripts.public_eval.commitment_features import features
from scripts.public_eval.linear import logistic


def gather():
    labels = cases()
    bag = []
    for split, oid, text in sources(Counter()):
        turns = material(text)["turns"]
        vectors = {}
        for i, t in enumerate(turns):
            if t.get("decision_line") or not (point := features(t["text"])):
                continue
            _, row, a, b = point
            if not _later_change(turns, i, t["text"][a:b]):
                vectors.setdefault(t["source_line"], row)
        bag.append((split, int(oid[:8], 16) % 5, vectors, {n: k for _, n, k in labels[oid]}))
    return bag


def fit(bag, exclude=-1):
    train = [
        (rows[line], label)
        for split, fold, rows, tags in bag
        if split == "dev" and fold != exclude
        for line, label in tags.items()
        if line in rows
    ]
    return logistic(
        [x for x, y in train], [{"P": 1, "G": 1, "R": 0.75, "C": 0.25}.get(y, 0) for _, y in train]
    )


def rank(bag, coeff, split):
    gathered = []
    for b, fold, rows, tags in bag:
        if b != split:
            continue
        beta = coeff[fold] if split == "dev" else coeff[-1]
        values = [
            (beta[0] + math.fsum(v * f for v, f in zip(beta[1:], row, strict=True)), line)
            for line, row in rows.items()
        ]
        gathered.append((sorted(values, key=lambda pair: -pair[0]), tags))
    return gathered


def score(gathered, threshold, cap):
    counts = Counter()
    size = []
    for values, tags in gathered:
        points = [p for pred, p in values[:cap] if pred >= threshold]
        counts.update(tags[p] for p in points if p in tags)
        size.append(len(points))
    return dict(
        cap=cap,
        threshold=threshold,
        total=sum(size),
        median=median(size),
        p95=sorted(size)[math.ceil(0.95 * len(size)) - 1],
        firm=counts["P"] + counts["G"],
        request=counts["R"],
        unclear=counts["C"],
        negative=counts["N"] + counts["I"] + counts["D"],
    )


def main():
    work = gather()
    coeff = {i: fit(work, i) for i in range(-1, 5)}
    training = rank(work, coeff, "dev")
    grid = [score(training, floor / 4, cap) for cap in (2, 3, 4, 6) for floor in range(-5, 12)]
    valid = [s for s in grid if s["median"] <= 2 and s["cap"] <= 4 and s["negative"] <= 6]
    optimum = max(
        valid,
        key=lambda s: (
            s["firm"] + 0.4 * s["request"] - 1.5 * s["negative"] - 0.01 * s["total"],
            s["threshold"],
        ),
    )
    holdout = score(rank(work, coeff, "review"), optimum["threshold"], optimum["cap"])
    data = {
        "folded_dev": grid,
        "picked": optimum,
        "later": holdout,
        "trained_coefficients": coeff[-1],
    }
    (DEST / "work-fit.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print("selected", optimum, "review", holdout)
    for x in grid:
        if x["cap"] == 4 and x["threshold"] % 0.5 == 0:
            print(x)


if __name__ == "__main__":
    main()
