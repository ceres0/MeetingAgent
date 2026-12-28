"""CPU-only 4B counterfactual replay. Run with scikit-learn 1.8.0:

    python -B -m scripts.public_eval.semantic_contrast_report

Each public reply has consecutive full-source and blank-source evaluations.
The direct score is logit(no) minus logit(yes). Subtracting blank from full
measures a shift in this margin. A positive shift need not be a negative
verdict on the full prompt. The blank-only arm measures source-free signal.

All learned scores leave the entire batch out. A/R/U counts are additional
stops among previously passing, non-copy, valid replies. pp_pass and pp_all
divide additional A stops by eligible and all public enterprise A respectively.
U is never used for learning, calibration, AUC or average precision.
"""

import hashlib
import json
from itertools import combinations

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.preprocessing import normalize

from scripts.public_eval.semantic_contrast import INSTRUCTION
from scripts.public_eval.semantic_embedding import REPLAY, cutoff, replies, summary, tally
from scripts.public_eval.semantic_judge import HOME, ROOT

OUT = ROOT / "docs/studio/field-validation/semantic-contrast.json"
BATCH_SIZE = 12


def read(rows):
    with np.load(HOME / "contrast.npz", allow_pickle=False) as f:
        if f["ids"].tolist() != [r["id"] for r in rows]:
            raise ValueError("contrast rows differ from the public replay")
        n = 2 * len(rows)
        votes, states, ms = f["votes"], f["states"], f["ms"]
        wall, prefix, tokens = float(f["wall"]), int(f["prefix"]), int(f["tokens"])
    if (
        votes.shape != (n,)
        or states.ndim != 2
        or len(states) != n
        or not np.isfinite(states).all()
        or not np.isfinite(votes).all()
        or ms.shape != ((n + BATCH_SIZE - 1) // BATCH_SIZE,)
        or not np.all(np.isfinite(ms) & (ms > 0))
        or not ms.sum() <= wall < np.inf
        or not 0 < prefix * n < tokens
    ):
        raise ValueError("invalid or incomplete paired activations")
    # The generator timer starts just before the prefix prefill. It excludes
    # model loading, tokenization, and serialization. Padding was not logged.
    cost = {
        "replies": n // 2,
        "prompts": n,
        "prefix_prefills": 1,
        "batch_size": BATCH_SIZE,
        "forward_batches": len(ms),
        "raw_tokens": tokens,
        "prefix_tokens": prefix,
        "cached_tokens_excluding_padding": tokens - (n - 1) * prefix,
        "wall_ms": wall,
        "batches_ms": round(float(ms.sum()), 2),
        "batch_p50_ms": round(float(np.median(ms)), 2),
        "batch_p95_ms": round(float(np.percentile(ms, 95)), 2),
        "amortized_pair_ms": round(wall / len(rows), 2),
        "state_width": states.shape[1],
    }
    digests = {
        "replay": REPLAY,
        "instruction": hashlib.sha256(INSTRUCTION.encode()).hexdigest(),
        "votes": hashlib.sha256(votes.tobytes()).hexdigest(),
        "states": hashlib.sha256(states.tobytes()).hexdigest(),
    }
    return votes, states, cost, digests


def probe(x, y, test):
    """Same training-only mean and row normalization as semantic_estimators."""
    train = (~test) & (y != "U")
    a = x[train]
    center = a.mean(axis=0)
    model = LogisticRegression(C=6, max_iter=500)
    model.fit(normalize(a - center), y[train] == "R")
    return model.decision_function(normalize(x[test] - center))


def crossfit(x, y, masks):
    """For each outer fold, calibrate using only inner OOF scores on its peers."""
    if x.ndim == 1:
        # Fixed logits need no fitting. Still isolate calibration by batch.
        scores = x
        inner = {k: np.where(test, np.nan, scores) for k, test in masks.items()}
    else:
        scores = np.full(len(y), np.nan)
        inner = {k: np.full(len(y), np.nan) for k in masks}
        for test in masks.values():
            scores[test] = probe(x, y, test)
        # Holding out i and j for training gives the inner validation scores
        # for j when i is outer, and vice versa. Fit that model only once.
        for i, j in combinations(masks, 2):
            both = masks[i] | masks[j]
            held = probe(x, y, both)
            inner[i][masks[j]] = held[masks[j][both]]
            inner[j][masks[i]] = held[masks[i][both]]
    if not np.isfinite(scores).all():
        raise ValueError("missing outer scores")
    flags = {"zero": scores > 0}
    thresholds = {}
    for k, test in masks.items():
        valid = inner[k]
        if not np.isfinite(valid[~test]).all() or not np.isnan(valid[test]).all():
            raise ValueError("invalid inner fold coverage")
        a = (y == "A") & ~test
        points = {
            "pool_2": cutoff(valid[a], 2),
            "max_fold_2": max(cutoff(valid[a & other], 2) for j, other in masks.items() if j != k),
        }
        thresholds[k] = {p: round(t, 7) for p, t in points.items()}
        for point, t in points.items():
            flags.setdefault(point, np.zeros(len(y), bool))[test] = scores[test] > t
    return scores, flags, thresholds


def report(x, y, masks, parts, all_a):
    scores, flags, thresholds = crossfit(x, y, masks)
    table = {}
    for k, part in parts.items():
        valid = part & (y != "U")
        table[k] = summary(y, part, all_a[k], scores, flags) | {
            "average_precision": round(
                float(average_precision_score(y[valid] == "R", scores[valid])), 5
            )
        }
    return {"thresholds": thresholds, "out_of_fold": table}, flags


def main():
    rows, all_a = replies()
    votes, states, cost, digests = read(rows)
    batch = np.array([r["batch"] for r in rows])
    y = np.array([r["label"] for r in rows])
    masks = {str(k): batch == k for k in np.unique(batch)}
    parts = {**masks, "pooled": np.ones(len(rows), dtype=bool)}
    all_a["pooled"] = sum(all_a.values())
    result = {
        "sha256": digests,
        "cost": cost,
        "panel": {k: tally(y, part) | {"all_A": all_a[k]} for k, part in parts.items()},
        "methods": {},
        "paired": {},
    }
    for kind, values in [("direct", votes), ("probe", states)]:
        full, blank = values[::2], values[1::2]
        predictions = {}
        for arm, x in [("full", full), ("blank", blank), ("full_minus_blank", full - blank)]:
            key = kind + "_" + arm
            stats, predictions[arm] = report(x, y, masks, parts, all_a)
            result["methods"][key] = stats
            print(key, stats["out_of_fold"]["pooled"], flush=True)
        result["paired"][kind] = {}
        for point, base in predictions["full"].items():
            diff = predictions["full_minus_blank"][point]
            result["paired"][kind][point] = {
                "both": tally(y, base & diff),
                "full_only": tally(y, base & ~diff),
                "difference_only": tally(y, diff & ~base),
            }
    if OUT.exists():
        if json.loads(OUT.read_bytes()) != result:
            raise ValueError("frozen 4B contrast report changed")
    else:
        OUT.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n")
    print(cost)


if __name__ == "__main__":
    main()
