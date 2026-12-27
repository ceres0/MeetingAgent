"""Fit a small classifier to aligned revision features. Only feature weights can leave the lab."""

import argparse
import json

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from meeting_agent.studio.evidence_alignment import features
from scripts.public_eval.enterprise_contrasts import contrasts
from scripts.public_eval.enterprise_nli import DATA


def eligible(x):
    return x["status"] == "ok" and not x["copy"] and x["before"] == "pass"


def fit(rows, synthetic, scale, weight, penalty):
    inputs = {k: [] for k in ("features", "y", "weight")}
    for _, source, claim, target in synthetic:
        inputs["features"].append(features(source, claim))
        inputs["y"].append(target)
        inputs["weight"].append(1.0)
    for x in rows:
        if x["label"] not in ("A", "R") or not eligible(x):
            continue
        inputs["features"].append(features(x["source"], x["claim"]))
        inputs["y"].append(int(x["label"] == "R"))
        inputs["weight"].append(scale * (weight if x["domain"] in ("issuer", "web", "pdf") else 1))
    vector = DictVectorizer(sparse=False)
    m = LogisticRegression(C=penalty, max_iter=500, tol=1e-8, random_state=932)
    m.fit(vector.fit_transform(inputs["features"]), inputs["y"], sample_weight=inputs["weight"])
    return {
        k: round(float(c), 6)
        for k, c in zip(vector.get_feature_names_out(), m.coef_[0], strict=True)
        if abs(c) > 0.000001
    } | {"bias": round(float(m.intercept_[0]), 6)}


def score(feat, coef):
    return coef["bias"] + sum(v * coef.get(k, 0.0) for k, v in feat.items())


def diagnostics(data, coef, opts):
    for group in ("older_issuer", "six", "retest", "all", "issuer"):

        def in_group(r, group=group):
            if group == "older_issuer":
                return r["stage"] != "retest" and r["domain"] == "issuer"
            if group == "six":
                return r["stage"] == "retest" and r["domain"] == "issuer"
            return group in ("all", r["stage"], r["domain"])

        samples = [r for r in data if eligible(r) and in_group(r)]
        y = np.array([r["label"] for r in samples])
        p = np.array([score(r["features"], coef) for r in samples])
        judge = y != "U"
        print(
            group,
            len(samples),
            round(roc_auc_score(y[judge] == "R", p[judge]), 3),
            [
                (t, *[int(sum((y == lab) & (p >= t))) for lab in "RAU"])
                for t in [-1, 0, 0.5, 1, 1.5, 2, 3, 4]
            ],
        )
        if opts.list and group == "issuer":
            for i in np.argsort(-p)[:24]:
                r = samples[i]
                f = r["features"]
                terms = sorted(
                    ((round(v * coef.get(tag, 0), 1), tag) for tag, v in f.items()), reverse=True
                )
                print(round(float(p[i]), 2), y[i], r["stage"], terms[:3])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--weight", default=1.0, type=float)
    parser.add_argument("--scale", default=4.0, type=float)
    parser.add_argument("--penalty", default=1.0, type=float)
    parser.add_argument("--basis", choices=["real", "contrasts", "both"], default="both")
    args = parser.parse_args()
    data = json.loads((DATA / "archive-rows.json").read_text())
    for row in data:
        row["features"] = features(row["source"], row["claim"])
    older = [v for v in data if v["stage"] != "retest"]
    coef = fit(
        [] if args.basis == "contrasts" else older,
        [] if args.basis == "real" else contrasts(),
        args.scale,
        args.weight,
        args.penalty,
    )
    print("top", sorted(coef.items(), key=lambda v: -abs(v[1]))[:16])
    diagnostics(data, coef, args)
