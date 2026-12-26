"""Five-fold ranking diagnostics with no access to any held-out audio answer text."""

import json
from collections import Counter, defaultdict
from zipfile import ZipFile

from meeting_agent.studio.evidence import EvidenceIndex, terms
from scripts.public_eval.linear import logistic
from scripts.public_eval.recording_qa import (
    CHECKSUM,
    FILE,
    REPORT,
    answer,
    english,
    load_doc,
    local_minutes,
    qmsum,
    sha,
    timeline,
)
from scripts.public_eval.temporal_features import features as derive
from scripts.public_eval.temporal_features import valid


class Capture:
    engine = "diagnostic"

    def __init__(self, index):
        self.index = index
        self.rows = {}

    def reorder(self, q, turns, order, scored):
        if valid(turns):
            self.rows = derive(self.index, q, order, scored, terms)
        return order


def train_cases():
    if sha(FILE) != CHECKSUM:
        raise ValueError("changed labels")
    with ZipFile(FILE) as zf:
        for ordinal, probe in enumerate(sorted(qmsum("academic", "train"), key=lambda r: r.uid)):
            human = [t for t in sorted(english(zf, probe.key)) if t.end > t.start >= 0]
            spans, stats = timeline(human, probe)
            d, _ = load_doc("manual", probe.key, 0, human)
            m = local_minutes(d)
            times = [(r["start"] + r["end"]) / 2 for r in d["turns"]]
            index = EvidenceIndex(d["turns"])
            for case, ranges in zip(probe.queries, spans, strict=True):
                capture = Capture(index)
                base = answer(d, case.question, m)
                answer(d, case.question, m, reranker=capture)
                anchors = [int(ref[1:]) - 1 for item in base["items"] for ref in item["refs"]][:5]
                relevant = {
                    i for i, t in enumerate(times) if any(r and r[0] <= t <= r[1] for r in ranges)
                }
                ranked = (
                    capture.rows
                    if base.get("intent") == "excerpts"
                    and anchors
                    and set(anchors) <= capture.rows.keys()
                    else {}
                )
                yield ordinal % 5, anchors, ranked, relevant, times


def fit(cases):
    x = []
    y = []
    for _, _, features, relevant, _times in cases:
        for i, row in features.items():
            x.append(row)
            y.append(int(i in relevant))
    return logistic(x, y)


def learned(beta, feats):
    return {
        i: beta[0] + sum(float(v) * a for v, a in zip(row, beta[1:], strict=True))
        for i, row in feats.items()
    }


def candidates(scores, times, span):
    order = sorted(scores, key=lambda i: -scores[i])
    if not span:
        return order
    chosen = []
    for i in order:
        if all(abs(times[j] - times[i]) >= span for j in chosen):
            chosen.append(i)
        if len(chosen) >= 5:
            break
    return chosen + [i for i in order if i not in chosen]


def measure(cases, beta, summary):
    for _, base, features, relevant, times in cases:
        models = {"point": learned(beta, features)}
        for level, at in (("short", 16), ("mid", 24), ("wide", 32)):
            models[level] = {
                i: f[0] + 0.7 * f[at] + 0.30 * f[at + 4] + 0.4 * f[at + 7]
                for i, f in features.items()
            }
        choices = {"base": base}
        for k, scores in models.items():
            for span in [0, 12, 30, 60]:
                choices[k + str(span)] = (
                    candidates(scores, times, span)[: len(base)] if scores else base
                )
        prior = bool(set(base) & relevant)
        for key, choice in choices.items():
            result = bool(set(choice) & relevant)
            summary[key].update(
                questions=1,
                eligible=int(bool(features)),
                refs=len(choice),
                first=int(bool(set(choice[:1]) & relevant)),
                five=int(result),
                gain=int(result and not prior),
                lost=int(prior and not result),
                no_refs=int(not choice),
            )


if __name__ == "__main__":
    REPORT.mkdir(exist_ok=True, parents=True, mode=0o700)
    trial = REPORT / "train.json"
    if trial.exists():
        raise ValueError("retain first fit")
    data = list(train_cases())
    if len(data) != 218:
        raise ValueError("changed questions")
    scores = defaultdict(Counter)
    for fold in range(5):
        train = [c for c in data if c[0] != fold]
        val = [c for c in data if c[0] == fold]
        measure(val, fit(train), scores)
    result = {
        "folds": [sum(c[0] == i for c in data) for i in range(5)],
        "arms": scores,
        "beta": fit(data),
    }
    with trial.open("x") as f:
        json.dump(result, f, indent=2)
    for k, row in scores.items():
        print(k, row["first"], row["five"], row["gain"], row["lost"], row["eligible"], row["refs"])
