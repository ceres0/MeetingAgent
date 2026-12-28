"""Offline E5 development control, restricted to the frozen 1.51 public replies.

Run from the repository root with the local Studio runtime for extract and
scikit-learn 1.8.0 for evaluate. No weights are trained on U, no vocabulary is
fitted and no example-level data is exported. Both phases require the same replay.

The two E5 sequences for every eligible pair are encoded once, with no caching
or padding. All controls share these calls. Timing covers feature extraction,
excluding model startup (reported separately), fitting and evaluation. Panel
A/R/U are counts among eligible replies. all_A counts all A in the same public
domains. Method A/R/U are additional stops, with pp_pass and pp_all using the
respective A denominators. AUC excludes U. pool_1 and pool_2 cap the pooled
inner validation false-positive rate at 1% and 2%. max_fold_2 applies the 2%
cap separately in every inner batch. None guarantees a cap on an unseen batch.

PYTHONPATH=src runtime/studio-bundles/1.51.0/bin/python -B scripts/public_eval/semantic_embedding.py extract
python -B scripts/public_eval/semantic_embedding.py evaluate

Subsequent extract/evaluate cycles verify the numeric results without changing
the recorded timings. Use record-repeat in place of evaluate to save one more
timing sample after a second matching extraction.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from time import perf_counter

import numpy as np

HOME = Path("data/local/semantic-v1")
REPLAY = "b80d032d60115502150aa62555c574c5824005a76d062dec3bb806f49cf04ca0"
E5 = Path("data/local/studio-real-20261226/models/e5")
CACHE = HOME / "emb" / "alignment.npz"
OUT = Path("docs/studio/field-validation/semantic-embedding.json")
BREAK = re.compile(r"[,，。！？!?；;\n]")


def replies():
    raw = (HOME / "prior.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != REPLAY:
        raise ValueError("expected the frozen public replay")
    all_a = Counter()
    rows = []
    for r in json.loads(raw):
        if r["domain"] not in {"issuer", "pdf", "web"}:
            continue
        if r["label"] == "A":
            all_a[r["batch"]] += 1
        if r["before"] == "pass" and r["status"] == "ok" and r["copy"] is False:
            rows.append(r)
    if len(rows) != 1172 or {r["label"] for r in rows} != set("ARU"):
        raise ValueError("unexpected public panel")
    for field in ("key", "source", "claim"):
        owner = {}
        if any(owner.setdefault(r[field], r["batch"]) != r["batch"] for r in rows):
            raise ValueError("cross-batch duplication")
    return rows, all_a


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9)


def encode(model, prefix, text):
    """One unpadded call per text. Use the same mean pooling as LocalReranker."""
    sentence = prefix + text
    seq = model._tokenizer.encode(sentence)
    if seq.overflowing:
        raise ValueError("truncated sequence")
    ids = np.asarray([seq.ids], dtype=np.int64)
    inputs = dict(
        input_ids=ids, attention_mask=np.ones_like(ids), token_type_ids=np.zeros_like(ids)
    )
    hidden = model._session.run(None, inputs)[0][0]
    pooled = unit(hidden.mean(axis=0))
    # Keep content tokens, excluding the E5 task prefix and punctuation. Group
    # contextual states by offsets rather than separately re-encoding segments.
    groups = np.cumsum([bool(BREAK.match(c)) for c in sentence])
    tokens, clauses = [], []
    for i, (lo, hi) in enumerate(seq.offsets):
        if lo >= len(prefix) - 1 and any(c.isalnum() for c in sentence[lo:hi]):
            tokens.append(i)
            clauses.append(groups[hi - 1])
    if not tokens:
        raise ValueError("no content tokens")
    return pooled, ids[0, tokens], unit(hidden[tokens]), np.asarray(clauses), ids.size


def coverage(values):
    """Global, weakest-token and lower-quartile support."""
    return [values.mean(), values.min(), np.sort(values)[: (len(values) + 3) // 4].mean()]


def exact_features(matches):
    covered = matches.any(axis=1)
    bigrams = matches[1:, 1:] & matches[:-1, :-1]
    return [covered.mean(), bigrams.any(axis=1).mean() if len(bigrams) else 0]


def support(sim, x, y, left, right):
    """Directional token support, ordered context, and single-clause coverage."""
    best = sim.argmax(axis=1)
    values = coverage(sim.max(axis=1))
    values.append((sim.argmax(axis=0)[best] == np.arange(len(x))).mean())
    # Require adjacent tokens to be supported in the same order. Compare
    # the direction of the contextual state change under free alignment.
    if min(sim.shape) > 1:
        aligned = (sim[:-1, :-1] + sim[1:, 1:]) / 2
        values.extend(coverage(aligned.max(axis=1)))
        delta = unit(np.diff(x, axis=0)) * unit(np.diff(y[best], axis=0))
        values.extend(coverage(delta.sum(axis=1)))
        values.append((np.diff(best) < 0).mean())
    else:
        values.extend([0.0] * 7)
    # Maximum support in a single clause vs allowing each token to
    # pick a different clause. Measure this in both directions.
    per_clause = np.stack([sim[:, right == c].max(axis=1) for c in np.unique(right)])
    single = [per_clause[:, left == c].mean(axis=1).max() for c in np.unique(left)]
    values.extend([np.mean(single), min(single)])
    return values


def features(q, p):
    a, i, x, left, _ = q
    b, j, y, right, _ = p
    matches = i[:, None] == j[None, :]
    lexical = [np.log(len(i) / len(j)), *exact_features(matches), *exact_features(matches.T)]
    sim = x @ y.T
    neural = [a @ b, *support(sim, x, y, left, right), *support(sim.T, y, x, right, left)]
    return lexical, neural


def extract(rows):
    from meeting_agent.studio.semantic import TOKENIZER, WEIGHTS, LocalReranker

    start = perf_counter()
    model = LocalReranker(E5)
    load = perf_counter() - start
    outputs = []
    for r in rows:
        start = perf_counter()
        q = encode(model, "query: ", r["claim"])
        p = encode(model, "passage: ", r["source"])
        middle = perf_counter()
        lexical, neural = features(q, p)
        end = perf_counter()
        outputs.append((lexical, neural, q[-1] + p[-1], middle - start, end - start))
    lexical, neural, tokens, encoding, elapsed = zip(*outputs, strict=True)
    CACHE.parent.mkdir(mode=0o700, exist_ok=True)
    np.savez(
        CACHE,
        replay=REPLAY,
        weights=WEIGHTS,
        tokenizer=TOKENIZER,
        lexical=lexical,
        neural=neural,
        tokens=tokens,
        load=load,
        encoding=encoding,
        elapsed=elapsed,
    )
    print(len(rows), sum(tokens), round(sum(elapsed), 3))


def estimates(matrix, y, train, test):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if matrix.shape[1] == 1:
        return -matrix[test, 0]
    train = train & (y != "U")
    model = make_pipeline(StandardScaler(), LogisticRegression(C=0.025, max_iter=1000))
    model.fit(matrix[train], y[train] == "R")
    return model.decision_function(matrix[test])


def cutoff(values, percent):
    # Strictly higher scores trigger review. Use integer ranks to keep ties safe.
    return float(np.sort(values)[::-1][len(values) * percent // 100])


def crossfit(matrix, batch, y):
    """Every threshold uses inner leave-batch-out scores from the training side."""
    scores = np.full(len(y), np.nan)
    decisions = {}
    thresholds = {}
    for holdout in np.unique(batch):
        outer = batch != holdout
        scores[~outer] = estimates(matrix, y, outer, ~outer)
        valid = np.full(len(y), np.nan)
        by_batch = []
        for group in np.unique(batch[outer]):
            inner = batch == group
            valid[inner] = estimates(matrix, y, outer & ~inner, inner)
            by_batch.append(cutoff(valid[inner & (y == "A")], 2))
        if not np.isfinite(valid[outer]).all() or not np.isnan(valid[~outer]).all():
            raise ValueError("inner fold coverage")
        a = valid[outer & (y == "A")]
        points = {"pool_1": cutoff(a, 1), "pool_2": cutoff(a, 2), "max_fold_2": max(by_batch)}
        thresholds[str(holdout)] = {k: round(v, 8) for k, v in points.items()}
        for k, v in points.items():
            flags = decisions.setdefault(k, np.zeros(len(y), dtype=bool))
            flags[~outer] = scores[~outer] > v
    if not np.isfinite(scores).all():
        raise ValueError("outer fold coverage")
    return scores, decisions, thresholds


def tally(y, mask):
    return {k: int(np.sum(mask & (y == k))) for k in "ARU"}


def summary(y, part, all_a, scores, flags):
    from sklearn.metrics import roc_auc_score

    ar = part & (y != "U")
    accepted = int(np.sum(part & (y == "A")))
    result = {"auc": round(float(roc_auc_score(y[ar] == "R", scores[ar])), 5)}
    for name, mask in flags.items():
        r = tally(y, part & mask)
        result[name] = r | {
            "pp_pass": round(100 * r["A"] / accepted, 4),
            "pp_all": round(100 * r["A"] / all_a, 4),
        }
    return result


def timing(data, part):
    elapsed = data["elapsed"][part] * 1000
    return {
        "onnx_calls": int(2 * part.sum()),
        "tokens": int(data["tokens"][part].sum()),
        "encode_ms": round(float(data["encoding"][part].sum() * 1000), 2),
        "total_ms": round(float(elapsed.sum()), 2),
        "pair_p50_ms": round(float(np.median(elapsed)), 2),
        "pair_p95_ms": round(float(np.percentile(elapsed, 95)), 2),
    }


def matched(y, source, cosine, aligned):
    """Paired outcomes. Also count distinct source keys behind each label."""
    result = {}
    for point, base in cosine.items():
        extra = aligned[point]
        result[point] = {}
        for name, mask in {
            "aligned_only": extra & ~base,
            "cosine_only": base & ~extra,
            "both": base & extra,
        }.items():
            result[point][name] = tally(y, mask) | {
                "sources": {k: len(set(source[mask & (y == k)])) for k in "ARU"}
            }
    return result


def evaluate(rows, all_a, *, record_repeat=False):
    batch = np.array([r["batch"] for r in rows])
    y = np.array([r["label"] for r in rows])
    parts = {str(name): batch == name for name in np.unique(batch)}
    parts["pooled"] = np.ones(len(rows), dtype=bool)
    all_a = {**all_a, "pooled": sum(all_a.values())}
    with np.load(CACHE, allow_pickle=False) as f:
        data = dict(f)
    lex, ctx = data["lexical"], data["neural"]
    both = np.column_stack([lex, ctx])
    if str(data["replay"]) != REPLAY or both.shape != (len(y), 32) or not np.isfinite(both).all():
        raise ValueError("check feature cache")
    result = {
        "sha256": {k: str(data[k]) for k in ("replay", "weights", "tokenizer")}
        | {"features": hashlib.sha256(both.tobytes()).hexdigest()},
        "load_ms": round(float(data["load"]) * 1000, 2),
        "panel": {
            k: tally(y, part) | {"all_A": all_a[k]} | timing(data, part)
            for k, part in parts.items()
        },
        "methods": {},
    }
    predictions = {}
    for name, matrix in {
        "cosine": ctx[:, :1],
        "overlap": lex,
        "aligned": ctx,
        "joint": both,
    }.items():
        scores, flags, thresholds = crossfit(matrix, batch, y)
        predictions[name] = flags
        report = {k: summary(y, part, all_a[k], scores, flags) for k, part in parts.items()}
        result["methods"][name] = {
            "dimensions": matrix.shape[1],
            "thresholds": thresholds,
            "out_of_fold": report,
        }
        print(name, report["pooled"])
    source = np.array([r["key"] for r in rows])
    result["paired"] = matched(y, source, predictions["cosine"], predictions["aligned"])
    if OUT.exists():
        previous = json.loads(OUT.read_bytes())
        repeat = previous.pop("repeat", None)
        if stable(previous) != stable(result):
            raise ValueError("offline replay changed")
        print("Reproduced frozen results, excluding machine timing")
        if not record_repeat:
            return
        if repeat or previous["panel"] == result["panel"]:
            raise ValueError("record only one distinct repeat")
        previous["repeat"] = {"load_ms": result["load_ms"], **result["panel"]["pooled"]}
        result = previous
    elif record_repeat:
        raise ValueError("evaluate the initial run first")
    OUT.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n")


def stable(report):
    """Leave first-run timings intact when verifying a fresh extraction."""
    return {
        k: stable(v) if isinstance(v, dict) else v
        for k, v in report.items()
        if not k.endswith("_ms")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("extract", "evaluate", "record-repeat"))
    phase = parser.parse_args().phase
    rows, all_a = replies()
    if phase == "extract":
        extract(rows)
    else:
        evaluate(rows, all_a, record_repeat=phase == "record-repeat")


if __name__ == "__main__":
    main()
