"""Fit a small turn-boundary model from public training data only (optional numpy)."""

import argparse
import json
from collections import Counter
from pathlib import Path

from meeting_agent.studio.boundary import decode, predict, vectors
from meeting_agent.studio.chapters import offsets
from scripts.public_eval.chapters_study import matched, metric
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build
from scripts.public_eval.sources import records


def rows():
    for r in records("vcsum", "train"):
        doc, mapping = build(r)
        turns = doc["turns"]
        pos = offsets(turns)
        features = vectors(turns, pos)
        expected = sorted(q.spans[0][0] for q in r.queries if q.spans[0][0] > 0)
        projection = [mapping[t["id"]] for t in turns]
        labels = [
            int(projection[i] in expected and projection[i] != projection[i - 1]) for i in features
        ]
        yield int(r.uid[:8], 16) % 5, pos, features, projection, expected, labels


def fit(data):
    import numpy as np

    x = np.asarray([[1.0, *v] for _, _, x, *_ in data for v in x.values()], dtype=float)
    y = np.asarray([label for *_, labels in data for label in labels], dtype=float)
    # IRLS for L2-regularized logistic regression. Exclude the intercept from shrinkage.
    penalty = 2 * np.eye(x.shape[1])
    penalty[0, 0] = 0
    beta = np.zeros(x.shape[1])
    for _ in range(24):
        p = 1 / (1 + np.exp(-np.clip(x @ beta, -32, 32)))
        step = np.linalg.solve(
            x.T @ ((p * (1 - p))[:, None] * x) + penalty, x.T @ (p - y) + penalty @ beta
        )
        beta -= step
        if abs(step).max() < 1e-8:
            break
    return [round(float(v), 7) for v in beta]


def evaluate(data):
    results = {}
    folds = []
    for fold in range(5):
        coefficients = fit([r for r in data if r[0] != fold])
        held = [r for r in data if r[0] == fold]
        folds.append(len(held))
        for _, pos, features, projection, target, _ in held:
            scores = predict(features, coefficients)
            for offset in (0, 0.5, 1, 1.5, 2, 2.5):
                for strength in (0, 0.5, 1, 2, 3, 4):
                    pred = decode(pos, scores, offset=offset, strength=strength)
                    source = [projection[i] for i in pred]
                    results.setdefault((offset, strength), Counter()).update(
                        predicted=len(pred),
                        reference=len(target),
                        exact=matched(source, target, 0),
                        near=matched(source, target, 1),
                    )
    ordered = sorted(
        [{"offset": key[0], "strength": key[1], **metric(row)} for key, row in results.items()],
        key=lambda v: -v["exact"]["f1"],
    )
    return {"folds": folds, "selection": "micro_exact_f1", "grid": ordered}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=HOME / "runs" / "boundaries")
    args = p.parse_args()
    data = list(rows())
    result = evaluate(data)
    params = result["grid"][0]
    coefficients = fit(data)
    args.out.mkdir(exist_ok=True, parents=True)
    with (args.out / "selection.json").open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    with (args.out / "boundary_weights.py").open("x") as f:
        f.write(
            '"""Trained on 191 public VCSum training meetings. See scripts/public_eval/train_boundaries.py."""\n\n'
        )
        f.write(
            "OFFSET = " + str(params["offset"]) + "\nSTRENGTH = " + str(params["strength"]) + "\n"
        )
        f.write("COEFFICIENTS = (\n" + "".join(f"    {w},\n" for w in coefficients) + ")\n")
    print(result["folds"], params)


if __name__ == "__main__":
    main()
