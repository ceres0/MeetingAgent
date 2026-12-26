"""Compare pointwise and pairwise evidence ranking on held-out training meetings."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass

from meeting_agent.studio.evidence import EvidenceIndex
from scripts.public_eval.collect import HOME
from scripts.public_eval.linear import logistic
from scripts.public_eval.rank_features import WIDTH, rerank, scores_for, table
from scripts.public_eval.score import build, ref_scores
from scripts.public_eval.sources import records

LANGUAGES = {"zh": ["mot", "vcsum"], "en": ["academic", "committee"]}


@dataclass
class Question:
    fold: int
    domain: str
    features: list
    positions: list
    spans: tuple
    deployed: dict


class Probe:
    def __init__(self, index):
        self.x = []
        self.ids = []
        self.index = index

    def reorder(self, question, turns, order, scored):
        self.ids = order[:WIDTH]
        self.x = table(self.index, question, self.ids, scored)
        return order


def gather(split, lang):
    for domain in LANGUAGES[lang]:
        for i, r in enumerate(sorted(records(domain, split), key=lambda x: x.uid)):
            doc, mapping = build(r)
            turns = doc["turns"]
            projection = [mapping[t["id"]] for t in turns]
            idx = EvidenceIndex(turns)
            for q in r.queries:
                arm = Probe(idx)
                idx.search(q.question, WIDTH, reranker=arm)
                before = idx.search(q.question, 5)
                deployed = ref_scores([mapping[t["id"]] for t in before], q.spans)
                yield Question(
                    i % 5, domain, arm.x, [projection[j] for j in arm.ids], q.spans, deployed
                )


def fit(data, mode):
    X = []
    y = []
    for q in data:
        pos = [int(any(a <= t <= b for a, b in q.spans)) for t in q.positions]
        if not (pos and 0 < sum(pos) < len(pos)):
            continue
        if mode == "pointwise":
            X.extend(q.features)
            y.extend(pos)
        else:
            good = [i for i, t in enumerate(pos) if t][:4]
            bad = [i for i, t in enumerate(pos) if not t][:6]
            for a in good:
                for b in bad:
                    v = [
                        int(x) - int(z) if isinstance(x, bool) else x - z
                        for x, z in zip(q.features[a], q.features[b], strict=True)
                    ]
                    X.extend([v, [-x for x in v]])
                    y.extend([1, 0])
    return logistic(X, y)


def evaluate(data, models, out):
    for q in data:
        out[q.domain]["control"].append(q.deployed)
        for mode, coef in models.items():
            xs = scores_for(q.features, coef)
            for alpha in (0.25, 0.50, 0.75, 1.0):
                order = rerank(xs, alpha)
                out[q.domain][f"{mode}-{alpha}"].append(
                    ref_scores([q.positions[i] for i in order], q.spans)
                )


def stats(out):
    return {
        k: {
            m: {
                "n": len(rows),
                "hit1": sum(r["hit1"] for r in rows),
                "hit5": sum(r["hit5"] for r in rows),
                "rr": round(sum(r["rr5"] for r in rows) / len(rows), 5),
            }
            for m, rows in d.items()
        }
        for k, d in out.items()
    }


def run(split, lang, path):
    result = defaultdict(lambda: defaultdict(list))
    data = list(gather(split, lang))
    f = path / (lang + "-models.json")
    keys = ["pointwise", "pairwise"]
    if split == "train":
        for fold in range(5):
            train = [q for q in data if q.fold != fold]
            evaluate(
                [q for q in data if q.fold == fold],
                {model: fit(train, model) for model in keys},
                result,
            )
        with f.open("x") as fp:
            json.dump({model: fit(data, model) for model in keys}, fp)
    else:
        evaluate(data, json.loads(f.read_text()), result)
    values = stats(result)
    with (path / f"{lang}-{split}.json").open("x") as fp:
        json.dump(values, fp, indent=2)
    for k, d in values.items():
        print(k, split, [(m, x["hit1"], x["hit5"]) for m, x in d.items()], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--splits", nargs="+", choices=["train", "dev"], required=True)
    args = p.parse_args()
    if not args.run.isalnum():
        p.error("simple names only")
    out = HOME / "runs" / args.run
    out.mkdir(exist_ok=True, parents=True)
    for split in args.splits:
        for lang in ("en", "zh"):
            run(split, lang, out)
