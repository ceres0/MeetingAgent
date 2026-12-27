"""Paired, document-grouped cross validation. Report scores across all operating points."""

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold

from scripts.public_eval.enterprise_contrasts import contrasts
from scripts.public_eval.enterprise_lexical import features
from scripts.public_eval.enterprise_linear import eligible, score
from scripts.public_eval.enterprise_nli import DATA

PUBLIC = Path(__file__).resolve().parents[2] / "docs/studio/field-validation"
GRID = (-1.0, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0)
GLOBAL = {"novel", "retention", "fraction"}


def enhance():
    for family, src, claim, target in contrasts():
        yield src, claim, target, 1.0
        if family == "independent":
            continue
        text = src.split("。")[0].rsplit("，", 1)[-1]
        # Add *identical* material to both sides, so trivial edits and
        # large paraphrases are seen in both classes.
        if len(text) > 2:
            n = int(hashlib.sha256((src + claim).encode()).hexdigest()[:8], 16)
            pad = (
                "项目组每季度复查各个区域的反馈，汇总结果以月度统计为准。",
                "今年现场工作保持平稳，客户服务体系已经上线。",
                "所有班组须遵守既有的登记制度，记录会后交给资料室。",
            )[n % 3]
            if n % 2:
                yield pad + src, pad + claim, target, 0.4
            else:
                yield src + pad, claim + pad, target, 0.4


def prepare(rows, augmented, extract=features):
    data = [(r["source"], r["claim"], int(r["label"] == "R"), 1.0) for r in rows]
    if augmented:
        data.extend(enhance())
    else:
        data.extend((s, t, y, 1.0) for _, s, t, y in contrasts())
    vector = DictVectorizer(sparse=False)
    x = vector.fit_transform(extract(s, t) for s, t, _, _ in data)
    return (
        x,
        np.array([row[2] for row in data]),
        np.array([row[3] for row in data]),
        vector.get_feature_names_out(),
    )


def include(names, mode):
    if mode == "global":
        return np.array([a in GLOBAL for a in names])
    if mode == "local":
        return np.array([a not in GLOBAL for a in names])
    if mode == "simple":
        return np.array([a.startswith(("add.", "drop.")) for a in names])
    return np.ones(len(names), dtype=bool)


def train(design, group_count, real_idx, terms, *, strength, mode="all", source="both", c=1.0):
    X, y, weights, names = design
    mask = include(names, mode)
    ids = list(real_idx) if source != "controls" else []
    if source != "real":
        ids.extend(range(group_count, len(y)))
    w = weights[ids] * np.array([strength * terms[i] if i < group_count else 1.0 for i in ids])
    classifier = LogisticRegression(C=c, max_iter=400, tol=1e-8, random_state=932)
    classifier.fit(X[ids][:, mask], y[ids], sample_weight=w)
    return {
        "bias": round(classifier.intercept_[0].item(), 6),
        **{
            str(tag): round(float(v), 6)
            for tag, v in zip(names[mask], classifier.coef_[0], strict=True)
            if abs(v) > 0.000001
        },
    }


def collect(rows, signals):
    def report(which):
        chosen = [r for r in rows if which(r)]
        y = [r["label"] for r in chosen]
        v = np.array([signals[r["id"]] for r in chosen])
        return {
            "n": len(v),
            "classes": dict(Counter(y)),
            "auc": round(
                roc_auc_score([c == "R" for c in y if c != "U"], v[np.array(y) != "U"]), 4
            ),
            "at": [[int(sum((np.array(y) == c) & (v >= cut))) for c in "RAU"] for cut in GRID],
        }

    return {
        "all": report(lambda r: True),
        "issuer": report(lambda r: r["domain"] == "issuer"),
        "six": report(lambda r: r["domain"] == "issuer" and r["stage"] == "retest"),
        "retest": report(lambda r: r["stage"] == "retest"),
    }


def experiment(rows, old, design, spec, strength=4.0, balance=1.0):
    n = len(rows)
    splits = GroupKFold(5).split(range(n), groups=[r["key"] for r in rows])
    groups = [balance if r["domain"] == "issuer" else 1.0 for r in rows]
    result = {}
    for train_ids, valid_ids in splits:
        learn = [i for i in train_ids if rows[i]["label"] in "AR"]
        coef = train(design, n, learn, groups, strength=strength, **spec)
        for idx in valid_ids:
            result[rows[idx]["id"]] = score(rows[idx]["f"], coef)
    fixed = train(design, n, old, groups, strength=strength, **spec)
    report = collect(rows, result)
    reports = {r["id"]: score(r["f"], fixed) for r in rows}
    separate = collect(rows, reports)
    report.update({"six": separate["six"], "retest": separate["retest"]})
    return report, fixed, result


def main(write):
    data = (DATA / "archive-rows.json").read_bytes()
    rows = [r for r in json.loads(data) if eligible(r)]
    old = [i for i, r in enumerate(rows) if r["stage"] != "retest" and r["label"] in "AR"]
    ms = []
    for r in rows:
        begin = time.perf_counter()
        r["f"] = features(r["source"], r["claim"])
        ms.append((time.perf_counter() - begin) * 1000)
    report = {
        "source": hashlib.sha256(data).hexdigest(),
        "thresholds": list(GRID),
        "variants": {},
        "latency_ms": [round(float(np.percentile(ms, p)), 4) for p in (50, 95)],
    }
    for augmented in [False, True]:
        design = prepare(rows, augmented)
        variants = (
            {
                "length": dict(mode="global", source="real"),
                "fitted": dict(source="real"),
                "controls": dict(source="controls"),
                "combined": {},
                "semantic": dict(mode="local"),
                "vocabulary": dict(mode="simple"),
            }
            if not augmented
            else {"context": {}, "aligned": dict(mode="local"), "sparse": dict(mode="simple")}
        )
        for label, spec in variants.items():
            stats, coef, signals = experiment(rows, old, design, spec)
            report["variants"][label] = stats
            print(label, [(k, g["auc"], g["at"][1:6]) for k, g in stats.items()], flush=True)
            if write:
                (DATA / f"dev-{label}.json").write_text(
                    json.dumps({"fixed": coef, "oof": signals}, sort_keys=True)
                )
    if write:
        (PUBLIC / "enterprise-alignment.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n"
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    main(p.parse_args().write)
