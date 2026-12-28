"""Leave entire public batches out while training the intervention scorer."""

import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score

from meeting_agent.studio import selective_review as review
from meeting_agent.studio.edit_support import identify

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "docs/studio/field-validation"
DEV = ROOT / "data/local/semantic-v1"
HOME = ROOT / "data/local/selective-v1"
OUT = PUBLIC / "selective-calibration.json"


def examples():
    for file, stamp in [
        ("prior", "b80d032d60115502150aa62555c574c5824005a76d062dec3bb806f49cf04ca0"),
        ("test-baseline", "adc8faf856d596d33209546638059d5ff55923dd0a3b953a18439f8cd9799183"),
    ]:
        path = DEV / (file + ".json")
        if hashlib.sha256(path.read_bytes()).hexdigest() != stamp:
            raise ValueError("changed development set")
        for i, r in enumerate(json.loads(path.read_bytes())):
            if file == "test-baseline":
                r["batch"] = "primary" if i < 186 else "past"
                r["before"] = r["normal"][0]
            if (
                r["domain"] in ("issuer", "pdf", "web")
                and r["before"] == "pass"
                and not r["copy"]
                and r["status"] == "ok"
            ):
                yield r


def design(r):
    s, t = r["source"], r["claim"]
    if not review.eligible(s, t):
        return {}, {}, {}
    evidence = review.collect(s, t)
    if evidence.observations != review.collect(s, t, True).observations:
        raise ValueError("unreachable probe")
    edits = identify(s, t)
    obs = evidence.observations
    return (
        review.representation([], edits),
        review.representation(obs, []),
        review.representation(obs, edits),
    )


def train(mode, data, y, g, reg):
    encoder = DictVectorizer(sparse=False)
    x = encoder.fit_transform([entry[mode] for entry in data])
    columns = encoder.get_feature_names_out()
    valid = y != "U"

    def fit(keep):
        mask = keep & valid
        return LogisticRegression(C=reg, max_iter=900, random_state=101, tol=1e-7).fit(
            x[mask], y[mask] == "R"
        )

    z = np.zeros(len(y))
    for batch in sorted(set(g)):
        test = g == batch
        z[test] = fit(~test).decision_function(x[test])
    model = fit(np.ones(len(y), bool))
    weights = {
        str(k): round(float(w), 6)
        for k, w in zip(columns, model.coef_[0], strict=True)
        if abs(w) > 0.000001
    }
    weights["bias"] = round(float(model.intercept_[0]), 6)
    return z, weights, model.decision_function(x)


def counts(mask, y):
    return {k: int((mask & (y == k)).sum()) for k in "RAU"}


def report(z, y, mask):
    keep = y != "U"
    return {
        "auc": round(roc_auc_score(y[keep] == "R", z[keep]), 5),
        "ap": round(average_precision_score(y[keep] == "R", z[keep]), 5),
        "additional": {
            str(t): counts((z >= t) & mask, y) for t in (-3, -2.5, -2, -1.5, -1, -0.5, 0, 0.5, 1)
        },
    }


def main():
    examples_list = list(examples())
    y = np.array([r["label"] for r in examples_list])
    g = np.array([r["batch"] for r in examples_list])
    data = [design(r) for r in examples_list]
    marked = np.array([bool(row[1]) for row in data])
    out = {"all": counts(np.ones(len(y), bool), y), "matched": counts(marked, y), "models": {}}
    for i, name in enumerate(["edits", "probes", "both"]):
        for reg in (0.15, 1.0):
            z, weights, fitted = train(i, data, y, g, reg)
            label = f"{name}-{reg}"
            summary = report(z, y, np.ones(len(y), bool))
            out["models"][label] = {
                "features": len(weights) - 1,
                "raw": summary,
                "confirmed": report(z, y, marked)["additional"],
            }
            print(
                label, summary["auc"], summary["ap"], out["models"][label]["confirmed"], flush=True
            )
            (HOME / (label + ".json")).write_text(json.dumps(weights, sort_keys=True))
            np.savez(HOME / (label + ".npz"), oof=z, fitted=fitted, marked=marked)
            if label == "both-0.15":
                out["selected"] = {}
                for key, values in (("out_of_fold", z), ("fitted", fitted)):
                    route = np.array(
                        [
                            review.select(v[1], float(value))
                            for v, value in zip(data, values, strict=True)
                        ]
                    )
                    out["selected"][key] = {
                        k: counts(route if k == "all" else route & (g == k), y)
                        for k in ("all", *sorted(set(g)))
                    }
    if OUT.exists() and json.loads(OUT.read_text()) != out:
        raise ValueError("different calibration")
    OUT.write_text(json.dumps(out, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
