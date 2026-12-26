"""Compare candidate rankers separately from the complete application.

All variants get the same source turns and question, never any answer,
human range, highlight flag or corpus-specific score parameter.
"""

import argparse
import json
import statistics
from collections import defaultdict

import numpy as np

from meeting_agent.studio.evidence import EvidenceIndex
from scripts.public_eval.collect import HOME
from scripts.public_eval.dense import Encoder
from scripts.public_eval.score import build, ref_scores
from scripts.public_eval.sources import records


def normalized(values):
    a = np.array(values, dtype=np.float32)
    return (a - a.min()) / (max(float(np.max(a) - np.min(a)), 1e-8))


def reciprocal(values):
    rank = np.argsort(np.argsort(-np.array(values), kind="stable"), kind="stable")
    return np.where(np.array(values) > 0, 1 / (10 + rank), 0)


def variants(index, question, row):
    basic = np.array(index.scores(question))
    role = np.array(index.scores(question, people=1, phrases=0.45))
    context = np.array(index.scores(question, context=0.65, people=1, phrases=0.45))
    yield "bm25", basic
    yield "role_phrase", role
    yield "with_context", context
    yield "e5", row
    yield "rrf", reciprocal(row) + reciprocal(context)
    yield "linear", normalized(row) + normalized(context)
    yield "lexical_first", normalized(row) * 0.5 + normalized(context)
    yield "semantic_first", normalized(row) * 1.5 + normalized(context)
    # Keep inference bounded to a lexical shortlist and compare three fusion weights.
    for width in (12, 32):
        ids = np.argsort(-context, kind="stable")[:width]
        for weight in (0.5, 1.0, 1.5):
            scores = np.zeros_like(context)
            scores[ids] = normalized(context[ids]) + normalized(row[ids]) * weight
            yield f"bounded_{width}_{weight}", scores


def study(domains, split):
    summary = {}
    encoder = Encoder()
    for domain in domains:
        stats = defaultdict(list)
        for r in records(domain, split):
            doc, ids = build(r)
            index = EvidenceIndex(doc["turns"])
            mapping = [ids[t["id"]] for t in doc["turns"]]
            matrix = encoder.matrix(r, doc)
            for q, row in zip(r.queries, matrix, strict=True):
                for key, values in variants(index, q.question, row):
                    top = [
                        mapping[j] for j in np.argsort(-values, kind="stable")[:5] if values[j] > 0
                    ]
                    stats[key].append(ref_scores(top, q.spans))
        summary[domain] = {
            name: {
                **{
                    field: round(statistics.mean(r[field] for r in items), 6)
                    for field in ("hit1", "hit5", "rr5", "no_refs")
                },
                "count": len(items),
            }
            for name, items in stats.items()
        }
        print(
            domain,
            " | ".join(
                k + ":" + str(round(d["hit1"] * 100, 1)) + "/" + str(round(d["hit5"] * 100, 1))
                for k, d in summary[domain].items()
            ),
            flush=True,
        )
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=["train", "dev"], required=True)
    p.add_argument("--output", required=True)
    args = p.parse_args()
    with (HOME / "runs" / args.output).open("x", encoding="utf-8") as out:
        json.dump(study(("academic", "mot", "committee", "vcsum"), args.split), out, indent=2)
        out.write("\n")
