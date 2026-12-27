"""Grouped development diagnostics, not blind acceptance or product thresholds."""

import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.preprocessing import normalize

from scripts.public_eval.enterprise_nli import DATA

OUT = Path(__file__).resolve().parents[2] / "docs/studio/field-validation/enterprise-encoders.json"


def summaries(rows, scores):
    y = np.array([r["label"] == "R" for r in rows])
    voted = scores > 0
    rank = np.argsort(-scores, kind="stable")
    return {
        "n": len(y),
        "R": int(y.sum()),
        "A": int((~y).sum()),
        "new_risk": int(sum(y & voted)),
        "new_false": int(sum((~y) & voted)),
        "roc_auc": round(float(roc_auc_score(y, scores)), 5),
        "ap": round(float(average_precision_score(y, scores)), 5),
        "risk_in_first_ten": int(sum(y[rank[:10]])),
    }


def fitted(x, rows):
    y = np.array([r["label"] == "R" for r in rows])
    groups = np.array([r["key"] for r in rows])
    s = np.zeros(len(rows))
    for a, b in GroupKFold(5).split(x, y, groups):
        if set(groups[a]) & set(groups[b]):
            raise ValueError("leaking source")
        center = x[a].mean(0)
        model = LogisticRegression(C=5, max_iter=500).fit(normalize(x[a] - center), y[a])
        s[b] = model.decision_function(normalize(x[b] - center))
    return s


def main():
    payload = (DATA / "archive-rows.json").read_bytes()
    source = hashlib.sha256(payload).hexdigest()
    rows = [
        r
        for r in json.loads(payload)
        if r["before"] == "pass" and not r["copy"] and r["label"] in "AR"
    ]
    info = {"all": {}, "issuer": {}, "six": {}, "timing": {}, "source": source}
    for name, methods in [
        ("ocnli", ["bert-raw"]),
        ("folded", ["bert-fold"]),
        ("vote", ["judge-large-issuer", "judge-large-rest"]),
    ]:
        values = {}
        for token in methods:
            z = np.load(DATA / f"archive-{token}.npz", allow_pickle=False)
            if str(z["digest"]) != source:
                raise ValueError("source drift")
            if name == "vote":
                info["timing"][token] = {
                    "n": len(z["ids"]),
                    "total_inputs": int(z["tokens"].sum()),
                    "fixed": int(z["prefix"]),
                    "prefix_ms": float(z["prefill_ms"]),
                    "median_ms": round(float(np.median(z["ms"])), 2),
                }
                fractions = z["votes"]
            else:
                info["timing"][token] = {
                    "n": len(z["ids"]),
                    "batch": int(z["batch"]),
                    "ms_per_example": round(float(sum(z["times"]) / len(z["ids"])), 2),
                }
                fractions = 0.5 - z["scores"][:, 0]
            for key, score, state in zip(z["ids"], fractions, z["states"], strict=True):
                if key in values:
                    raise ValueError("duplicate")
                values[key] = (score, state)
        for group in ("all", "issuer"):
            pool = rows if group == "all" else [r for r in rows if r["domain"] == group]
            raw = np.array([values[r["id"]][0] for r in pool])
            states = np.stack([values[r["id"]][1] for r in pool])
            metrics = {name: raw}
            if name == "vote":
                metrics["vote_probe"] = fitted(states, pool)
            if name == "folded":
                for j, layer in enumerate([8, 12]):
                    metrics[f"layer{layer}"] = fitted(states[:, j], pool)
            for key, scores in metrics.items():
                info[group][key] = summaries(pool, scores)
                if group == "issuer":
                    block = [i for i, r in enumerate(pool) if r["stage"] == "retest"]
                    info["six"][key] = summaries([pool[i] for i in block], scores[block])
    print(json.dumps(info["issuer"], indent=2))
    OUT.write_text(json.dumps(info, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
