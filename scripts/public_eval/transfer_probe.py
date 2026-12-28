"""Out-of-batch semantic control on prior outputs only, never on new companies."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import normalize

from scripts.public_eval.enterprise_nli import compute

ROOT = Path(__file__).resolve().parents[2]
EARLY = ROOT / "data/local/route-v1"


def representations(batch, rows):
    cache = EARLY / f"features-{batch}.npz"
    if not cache.exists():
        examples = [(r["id"], r["source"], r["claim"]) for r in rows]
        features, ms = compute(examples, "mps", 16, "fold")
        keys = [x[0] for x in examples]
        np.savez_compressed(
            cache,
            ids=keys,
            times=ms,
            p=[features[k][0] for k in keys],
            states=[features[k][1] for k in keys],
        )
    d = np.load(cache)
    if [r["id"] for r in rows] != list(d["ids"]):
        raise ValueError("different population")
    return d["p"], d["states"], d["times"]


def metrics(rows, p, cuts):
    y = np.array([r["label"] for r in rows])
    idx = y != "U"
    return {
        "auc": round(float(roc_auc_score(y[idx] == "R", p[idx])), 4),
        "scores": {str(c): dict(Counter(y[p >= c].tolist())) for c in cuts},
    }


def main():
    archive = json.loads((EARLY / "development.json").read_text())
    fresh = json.loads((EARLY / "test-baseline.json").read_text())
    batches = {
        "prior": [
            r
            for r in archive
            if r["domain"] in ("web", "issuer", "pdf")
            and r["before"] == "pass"
            and not r["copy"]
            and r["status"] == "ok"
        ],
        "failed": [
            r for r in fresh if r["normal"][0] == "pass" and not r["copy"] and r["status"] == "ok"
        ],
    }
    reps = {k: representations(k, v) for k, v in batches.items()}
    y = np.array([r["label"] for r in batches["prior"]])
    idx = y != "U"
    out = {
        "costs": {
            k: {"count": len(v[0]), "ms": round(float(v[2].sum()), 1)} for k, v in reps.items()
        }
    }
    rows = batches["failed"]
    routed = json.loads((EARLY / "test-candidate.json").read_text())
    alerts = {r["id"] for r in routed if r["normal"][2]}
    requested = np.array([r["id"] in alerts for r in rows])
    out["selective"] = {"requests": int(requested.sum())}
    out["entailment"] = metrics(rows, 1 - reps["failed"][0][:, 0], (0.5, 0.9, 0.99))
    for j in (0, 1):
        train = reps["prior"][1][idx, j, :]
        test = reps["failed"][1][:, j, :]
        center = train.mean(0)
        fit = LogisticRegression(C=5, max_iter=500, random_state=644).fit(
            normalize(train - center), y[idx] == "R"
        )
        out[f"probe_{j}"] = metrics(
            rows, fit.decision_function(normalize(test - center)), (-1, -0.5, 0, 0.5)
        )
        if j == 0 and requested.any():
            selected = [r for r, pick in zip(rows, requested, strict=True) if pick]
            _, vectors, ms = representations("requested", selected)
            values = fit.decision_function(normalize(vectors[:, j, :] - center))
            out["selective"].update(
                ms=round(float(sum(ms)), 1),
                at_05=dict(
                    Counter(r["label"] for r, v in zip(selected, values, strict=True) if v >= 0.5)
                ),
            )
    path = ROOT / "docs/studio/field-validation/transfer-neural.json"
    if path.exists():
        existing = json.loads(path.read_text())
        if any(existing[k] != out[k] for k in existing if k != "selective"):
            raise ValueError("changed earlier run")
    path.write_text(json.dumps(out, sort_keys=True, indent=2) + "\n")
    print(out)


if __name__ == "__main__":
    main()
