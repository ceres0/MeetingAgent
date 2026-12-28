"""Nested exclusion of whole meeting panels. Fit only old, valid, accepted paraphrases."""

import hashlib
import itertools
import json

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score

from meeting_agent.studio import market_review as policy
from scripts.public_eval.selective_fit import HOME as OLD
from scripts.public_eval.selective_fit import PUBLIC, ROOT, counts, examples

HOME = ROOT / "data/local/market-v1"
OUT = PUBLIC / "market-fit.json"
C = 0.5


def old_data():
    yield from examples()
    path = OLD / "test-baseline.json"
    if (
        hashlib.sha256(path.read_bytes()).hexdigest()
        != "01c775b260782e24cfe307b7487b95efa3e5d253536acb719248cbe8a7aac243"
    ):
        raise ValueError("changed prior outputs")
    for row in json.loads(path.read_bytes()):
        if row["normal"][0] == "pass" and not row["copy"] and row["status"] == "ok":
            yield row | {"batch": "replication"}


def vector(row):
    s, t = row["source"], row["claim"]
    if not policy.prior.eligible(s, t):
        return {}
    old = policy.original(s, t)
    report = policy.review(s, t, old)
    if report.observations != policy.review(s, t, old, True).observations:
        raise ValueError("inconsistent dispatch")
    if not report.observations:
        return {}
    return policy.features(report, s, t)


def run():
    rows = list(old_data())
    g = np.array([r["batch"] for r in rows])
    y = np.array([r["label"] for r in rows])
    data = [vector(r) for r in rows]
    labels = sorted(set(g))
    encoder = DictVectorizer(sparse=False)
    x = encoder.fit_transform(data)
    names = encoder.get_feature_names_out()
    present = np.array([bool(d) for d in data])
    valid = (y != "U") & present

    def learn(exclude):
        train = valid & ~np.isin(g, exclude)
        m = LogisticRegression(C=C, random_state=72, tol=1e-7, max_iter=1000).fit(
            x[train], y[train] == "R"
        )
        w = {
            str(name): round(float(v), 6)
            for name, v in zip(names, m.coef_[0], strict=True)
            if abs(v) > 1e-6
        }
        w["bias"] = round(float(m.intercept_[0]), 6)
        return m.decision_function(x), w

    held = {k: [] for k in labels}
    for i, j in itertools.combinations(labels, 2):
        pred, _ = learn((i, j))
        for k in (i, j):
            held[k].append(pred[g == k])
    predictions = np.zeros((len(y), len(labels) - 1))
    for k in labels:
        predictions[g == k] = np.array(held[k]).T
    fits = [learn((k,)) for k in labels]
    scores = np.array([r[0] for r in fits]).T
    output = [r[1] for r in fits]
    (HOME / "committee.json").write_text(json.dumps(output, sort_keys=True))
    np.savez(HOME / "exclusion.npz", oof=predictions, fit=scores, present=present)
    raw = {
        "groups": labels,
        "C": C,
        "eligible": counts(np.ones(len(y), bool), y),
        "findings": counts(present, y),
        "committee": {},
    }
    for kind, z in [
        ("low", predictions.min(1)),
        ("mean", predictions.mean(1)),
        ("high", predictions.max(1)),
        ("fit", scores.min(1)),
    ]:
        tests = {}
        for cut in [-2, -1.5, -1, -0.75, -0.5, -0.25, 0, 0.25, 0.5, 0.75, 1]:
            mask = present & (z >= cut)
            tests[str(cut)] = counts(mask, y)
        raw["committee"][kind] = {
            "auc": round(float(roc_auc_score(y[valid] == "R", z[valid])), 5),
            "ap": round(float(average_precision_score(y[valid] == "R", z[valid])), 5),
            "incremental": tests,
        }
        print(kind, raw["committee"][kind]["auc"], tests)
    return raw


if __name__ == "__main__":
    obj = run()
    if OUT.exists() and json.loads(OUT.read_bytes()) != obj:
        raise ValueError("preserve the original fit")
    OUT.write_text(json.dumps(obj, sort_keys=True, indent=2) + "\n")
