"""Measure support thresholds on training/development controls only. No model calls."""

import argparse
import json
import math
from collections import defaultdict

from meeting_agent.studio.evidence import EvidenceIndex, focused_text, terms
from scripts.public_eval.collect import HOME
from scripts.public_eval.negative_controls import controls
from scripts.public_eval.score import build, ref_scores
from scripts.public_eval.sources import records


def features(ix, q):
    query = focused_text(q) or q
    keys = set(terms(query))
    scores = ix.scores(q, people=1, phrases=0.25, context=0.18)
    top = [i for i in sorted(range(len(scores)), key=lambda k: -scores[k]) if scores[i] > 0][:5]
    if not keys or not top:
        return top, [0.0] * 9

    def weight(k):
        return 1 + min(2, math.log((ix.size + 1) / (1 + len(ix.postings.get(k, ())))))

    total = sum(map(weight, keys))
    union = set(k for k in keys if k in ix.postings)
    best = max([set(ix.tf[i]) & keys for i in top], key=lambda t: sum(map(weight, t)))
    partial = set().union(*(set(ix.tf[i]) & keys for i in top[:3]))
    coverage = len(union) / len(keys)
    c1 = len(best) / len(keys)
    c3 = len(partial) / len(keys)
    w1 = sum(map(weight, best)) / total
    w3 = sum(map(weight, partial)) / total
    wc = sum(map(weight, union)) / total
    return top, [
        round(v, 4)
        for v in (
            coverage,
            c1,
            c3,
            w1,
            w3,
            wc,
            0.6 * w1 + 0.4 * wc,
            0.7 * c1 + 0.3 * coverage,
            0.4 * w1 + 0.3 * w3 + 0.3 * wc,
        )
    ]


def build_rows(kind, split):
    data = list(records(kind, split))
    mismatch = defaultdict(list)
    for i, j, k in controls(data):
        mismatch[k].append(data[i].queries[j])
    rows = []
    for i, r in enumerate(data):
        doc, ids = build(r)
        ix = EvidenceIndex(doc["turns"])
        for flag, queries in ((1, r.queries), (0, mismatch[i])):
            for q in queries:
                top, f = features(ix, q.question)
                good = ref_scores([ids[doc["turns"][j]["id"]] for j in top], q.spans)
                rows.append((flag, good["hit1"] if flag else 0, good["hit5"] if flag else 0, f))
    return rows


def report(data):
    for kind, rows in data.items():
        actual = [r for r in rows if r[0] == 1]
        missing = [r for r in rows if r[0] == 0]
        print(
            kind,
            len(actual),
            len(missing),
            "base hit1/5",
            sum(r[1] for r in actual),
            sum(r[2] for r in actual),
        )
        for feat in [0, 1, 3, 5, 6, 7, 8]:
            print(
                feat,
                " ".join(
                    f"{t}:{sum(r[1] for r in actual if r[3][feat] >= t)}/{sum(r[2] for r in actual if r[3][feat] >= t)}/{sum(r[3][feat] < t for r in missing)}"
                    for t in [0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6]
                ),
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["train", "dev"])
    args = p.parse_args()
    d = {name: build_rows(name, args.split) for name in ("academic", "committee", "mot", "vcsum")}
    path = HOME / "runs" / ("calibration-" + args.split + ".json")
    path.write_text(json.dumps(d))
    report(d)
