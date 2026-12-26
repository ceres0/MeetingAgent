"""Do follow-ups gain from neighboring topic density or length-normalized responses?"""

import argparse
import json
import re
import statistics
from collections import defaultdict

import numpy as np

from meeting_agent.studio.evidence import EvidenceIndex, focused_text, terms
from scripts.public_eval.collect import HOME
from scripts.public_eval.dense import Encoder
from scripts.public_eval.score import build, ref_scores
from scripts.public_eval.sources import records


def norm(row):
    return row / max(1e-5, row.max())


def variants(index, question, row):
    baseline = np.array(index.scores(question, people=1, phrases=0.45, context=0.15))
    weights = index.weights(focused_text(question))
    length = np.array([sum(1 for _ in terms(t["text"])) for t in index.turns])
    nontrivial = 0.5 + np.minimum(1, length / 15) * 0.5
    is_question = np.array([bool(re.search(r"[?？]\s*$", t["text"])) for t in index.turns])
    full = nontrivial * (1 - is_question * 0.22)
    yield "baseline", baseline
    yield "substantive", baseline * full
    dense = (row - row.min()) / max(1e-6, row.max() - row.min())
    for width in [3, 8, 16]:
        if len(row) <= width * 2 + 1:
            continue
        kernel = np.exp(-np.abs(np.arange(-width, width + 1)) / (0.65 * width))
        support = np.zeros_like(baseline)
        for key, weight in weights.items():
            presence = np.zeros(len(row))
            presence[index.postings[key]] = 1
            neighboring = np.convolve(presence, kernel, "same")
            support += weight * np.minimum(2.0, np.sqrt(neighboring))
        combined = (baseline * 0.65 + (norm(support) * baseline.max()) * 0.35) * full
        yield f"topic{width}", combined
        yield (
            f"low_topic{width}",
            (baseline + 0.22 * norm(support) * baseline.max()) * (0.6 + 0.4 * full),
        )
        yield f"lexical_cluster{width}", (baseline + norm(support) * baseline.max()) * full
        yield f"hybrid{width}", norm(combined) + dense
        if width == 8:
            field = dense + np.convolve(dense, kernel / kernel.sum(), "same")
            yield "semantic_window", norm(baseline) + norm(field)
            yield "dense_long", norm(baseline * full) + dense * full


def study(split):
    result = {}
    encoder = Encoder()
    for kind in ("academic", "committee", "mot", "vcsum"):
        scores = defaultdict(list)
        for r in records(kind, split):
            doc, mapping = build(r)
            ix = EvidenceIndex(doc["turns"])
            ids = [mapping[t["id"]] for t in doc["turns"]]
            matrix = encoder.matrix(r, doc)
            for q, m in zip(r.queries, matrix, strict=True):
                for name, row in variants(ix, q.question, m):
                    idx = [ids[n] for n in np.argsort(-row, kind="stable")[:5] if row[n] > 0]
                    scores[name].append(ref_scores(idx, q.spans))
        result[kind] = {
            name: [
                len(items),
                sum(i["hit1"] for i in items),
                sum(i["hit5"] for i in items),
                round(statistics.mean(i["rr5"] for i in items), 4),
            ]
            for name, items in scores.items()
        }
        print(kind, result[kind], flush=True)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["train", "dev"], required=True)
    args = p.parse_args()
    with (HOME / "runs" / f"dialogue-{args.split}.json").open("x") as out:
        json.dump(study(args.split), out, indent=2)
