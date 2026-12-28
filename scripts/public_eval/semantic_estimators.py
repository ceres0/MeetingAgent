"""CPU feature ablations and local language-model probes on prior batches.
Run with a separate scikit-learn installation. Fits never use the evaluation batch.
"""

import json
from collections import Counter

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.preprocessing import normalize

from meeting_agent.studio.support_graph import features
from scripts.public_eval.semantic_judge import HOME, ROOT, eligible


def probability(x, y, groups, kind):
    z = np.zeros(len(y))
    for group in sorted(set(groups)):
        train = (groups != group) & (y != "U")
        valid = groups == group
        a, b = x[train], x[valid]
        if kind == "probe":
            center = a.mean(0)
            a, b = normalize(a - center), normalize(b - center)
        f = LogisticRegression(C=6 if kind == "probe" else 0.35, max_iter=500)
        f.fit(a, y[train] == "R")
        z[valid] = f.predict_proba(b)[:, 1]
    return z


def counts(y, mask):
    return {k: int((mask & (y == k)).sum()) for k in "RAU"}


def summary(y, z, cuts):
    valid = y != "U"
    return {
        "auc": round(float(roc_auc_score(y[valid] == "R", z[valid])), 4),
        "average_precision": round(float(average_precision_score(y[valid] == "R", z[valid])), 4),
        "at": {str(t): counts(y, z >= t) for t in cuts},
    }


def main():
    data = json.loads((HOME / "prior.json").read_text())
    rows = [r for r in data if eligible(r)]
    judge = np.load(HOME / "judge.npz")
    if [r["id"] for r in rows] != list(judge["ids"]):
        raise ValueError("unaligned judgments")
    groups = np.array([r["batch"] for r in rows])
    y = np.array([r["label"] for r in rows])
    logits = judge["logits"]
    design = DictVectorizer(sparse=False).fit_transform(
        features(r["source"], r["claim"]) for r in rows
    )
    scores = {
        "alignment": probability(design, y, groups, "graph"),
        "probe": probability(judge["states"], y, groups, "probe"),
        "readout": probability(logits - logits.mean(1, keepdims=True), y, groups, "lr"),
    }
    report = {
        k: summary(y, v, [0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6]) for k, v in scores.items()
    }
    report["direct"] = summary(y, np.max(logits[:, 1:], axis=1) - logits[:, 0], [-4, -2, 0, 2, 4])
    report["population"] = dict(Counter(y.tolist()))
    report["calls"] = len(y)
    report["input_tokens"] = int(judge["tokens"])
    report["cached_input_tokens"] = int(judge["tokens"] - (len(y) - 1) * judge["prefix"])
    report["wall_ms"] = round(float(judge["ms"].sum() + judge["warm"]), 2)
    report["median_ms"] = round(float(np.median(judge["ms"])), 3)
    dest = ROOT / "docs/studio/field-validation/semantic-probes.json"
    if dest.exists() and json.loads(dest.read_text()) != report:
        raise ValueError("replay changed")
    dest.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print({k: (report[k]["auc"], report[k]["at"]["0.4"]) for k in scores})
    np.savez_compressed(HOME / "predictions.npz", **scores)


if __name__ == "__main__":
    main()
