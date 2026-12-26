"""Re-rank a fixed lexical shortlist with a pinned multilingual cross encoder."""

import argparse
import json
import statistics
import time
from collections import defaultdict

from meeting_agent.studio.evidence import EvidenceIndex
from meeting_agent.studio.semantic import LocalCrossEncoder
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, ref_scores
from scripts.public_eval.sources import records

MODEL = HOME / "models/cross"


def scaled(xs):
    low = min(xs)
    diff = max(xs) - low
    return [(v - low) / max(diff, 1e-8) for v in xs]


class Cross(LocalCrossEncoder):
    def reorder(self, question, turns, order, scored):
        keys = order[:12]

        a = self.score_pairs(question, turns, keys)
        sparse = scaled([scored[i] for i in keys])
        variants = {}
        for mode, vector in [("cross", a)]:
            norm = scaled(vector)
            for weight in (0.25, 0.5, 0.75, 1.0):
                indexes = sorted(
                    range(len(keys)), key=lambda i: -((1 - weight) * sparse[i] + weight * norm[i])
                )
                variants[f"{mode}_{weight}"] = [keys[i] for i in indexes]
        self.previous = variants
        return order


def study(encoder, domain, split):
    results = defaultdict(list)
    times = []
    for ix, r in enumerate(records(domain, split)):
        doc, mapping = build(r)
        turns = doc["turns"]
        label = [mapping[t["id"]] for t in turns]
        index = EvidenceIndex(turns)
        for q in r.queries:
            encoder.previous = None
            t0 = time.monotonic()
            hits = index.search(q.question, 12, reranker=encoder)
            times.append(1000 * (time.monotonic() - t0))
            current = index.search(q.question, 12)
            options = {
                "raw": [mapping[t["id"]] for t in hits],
                "default": [mapping[t["id"]] for t in current],
            }
            for w in (0.25, 0.5, 0.75, 1.0):
                key = f"cross_{w}"
                options[key] = [label[i] for i in (encoder.previous or {}).get(key, [])]
            for k, order in options.items():
                results[k].append(ref_scores(order, q.spans))
        if ix % 10 == 9:
            print(domain, split, ix + 1, len(times), round(sum(times) / 1000, 1), flush=True)
    return {
        "count": len(times),
        "median_ms": round(statistics.median(times), 2),
        "metrics": {
            k: {
                "hit1": sum(i["hit1"] for i in rows),
                "hit5": sum(i["hit5"] for i in rows),
                "rr5": round(statistics.mean(i["rr5"] for i in rows), 5),
            }
            for k, rows in results.items()
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--splits", nargs="+", choices=["train", "dev"], required=True)
    args = p.parse_args()
    if not args.run.isalnum():
        p.error("choose a simple name")
    model = Cross(MODEL)
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    for split in args.splits:
        for corpus in ("academic", "committee", "mot", "vcsum"):
            f = out / f"{corpus}-{split}.json"
            if f.exists():
                continue
            result = study(model, corpus, split)
            print(corpus, split, result, flush=True)
            with f.open("x") as dest:
                json.dump(result, dest, indent=2)
