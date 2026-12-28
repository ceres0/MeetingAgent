"""Summarize prior checkpoints and transfer decisions without sharing any vectors."""

import json
from collections import Counter

import numpy as np
from sklearn.metrics import roc_auc_score

from scripts.public_eval.enterprise_baselines import OUT, fitted
from scripts.public_eval.enterprise_linear import eligible
from scripts.public_eval.enterprise_nli import DATA


def report(rows, votes):
    safe = [r for r in rows if r["label"] in "AR"]
    scores = [votes[r["id"]] for r in safe]
    y = [r["label"] == "R" for r in safe]
    return {
        "count": dict(Counter(r["label"] for r in rows)),
        "auc": round(float(roc_auc_score(y, scores)), 4),
        "at": [
            [sum(int(votes[r["id"]] > cut and r["label"] == k) for r in rows) for k in "RAU"]
            for cut in [-1, 0, 1, 2]
        ],
    }


def scores(stage, models, *, include_states=True):
    votes = {}
    states = {}
    totals = {}
    for name in models:
        data = np.load(DATA / f"{stage}-{name}.npz", allow_pickle=False)
        # NPZ does not memoize array reads. Decompress each array once and
        # skip the activation matrix for scalar-only comparisons.
        vectors = data["states"] if include_states and "states" in data else None
        results = data["scores"] if "scores" in data else data["votes"]
        for i, k in enumerate(data["ids"]):
            if k in votes:
                raise ValueError("duplicate score")
            if "scores" in data:
                # Compare non-entailment vs entailment at equal evidence.
                a = np.clip(float(results[i, 0]), 1e-7, 1.0 - 1e-7)
                votes[k] = np.log((1.0 - a) / a)
            else:
                votes[k] = float(results[i])
            if vectors is not None:
                states[k] = vectors[i]
        if "ms" in data:
            totals[name] = {
                "probes": len(data["ids"]),
                "p50": round(float(np.median(data["ms"])), 2),
                "p95": round(float(np.percentile(data["ms"], 95)), 2),
                "ms": round(float(sum(data["ms"]) + data["prefill_ms"]), 2),
                "raw_tokens": int(data["tokens"].sum()),
                "with_shared_prefix": int(
                    data["tokens"].sum() - (len(data["ids"]) - 1) * int(data["prefix"])
                ),
            }
        elif "batch" in data:
            totals[name] = {
                "examples": len(data["ids"]),
                "total_ms": round(float(sum(data["times"])), 2),
                "batch_size": int(data["batch"]),
            }
        data.close()
    return votes, states, totals


def experiment(stage):
    rows = [r for r in json.loads((DATA / f"{stage}-rows.json").read_bytes()) if eligible(r)]
    old = stage == "archive"
    groups = (
        {"transfer": rows}
        if not old
        else {
            "retest": [r for r in rows if r["stage"] == "retest"],
            "six": [r for r in rows if r["stage"] == "retest" and r["domain"] == "issuer"],
        }
    )
    output = {}
    for name in ["judge-large", "focus-large", "bert-fold"] + [
        f"adapt-{kind}-{n}" for kind in ("plain", "plus") for n in ((1, 2, 3) if old else (2,))
    ]:
        blocks = [name + "-issuer", name + "-rest"] if old and "large" in name else [name]
        votes, states, budget = scores(stage, blocks)
        output[name] = {k: report(batch, votes) for k, batch in groups.items()}
        if budget:
            output[name]["timing"] = budget
        if name == "focus-large" and old:
            for k, sub in [("all", rows), ("issuer", [r for r in rows if r["domain"] == "issuer"])]:
                batch = [r for r in sub if r["label"] in "AR"]
                x = np.stack([states[r["id"]] for r in batch])
                v = dict(zip((r["id"] for r in batch), fitted(x, batch), strict=True))
                output[name][k] = report(sub, votes)
                output[name][k + "_probe"] = report(batch, v)
    return output


if __name__ == "__main__":
    results = {
        "thresholds": [-1, 0, 1, 2],
        "classes": ["R", "A", "U"],
        **{k: experiment(k) for k in ("archive", "bridge")},
    }
    dest = OUT.with_name("enterprise-neural.json")
    if dest.exists() and json.loads(dest.read_text()) != results:
        raise ValueError("frozen scores")
    dest.write_text(json.dumps(results, sort_keys=True, indent=2) + "\n")
    for stage, group in [("archive", "six"), ("bridge", "transfer")]:
        print(stage, {k: v[group]["at"][1] for k, v in results[stage].items()})
