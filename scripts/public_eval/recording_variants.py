"""Compare first hits and the cost of removing repeated nearby results."""

import argparse
import json
from collections import Counter, defaultdict

from scripts.public_eval.recording_qa import REPORT, answer, load_doc, local_minutes, references
from scripts.public_eval.recording_rank import Capture, EvidenceIndex, train_cases


def dev_cases(mode):
    for number, (probe, duration, manual, marks, _) in enumerate(references("dev")):
        doc, _ = load_doc(mode, probe.key, duration, manual)
        m = local_minutes(doc)
        times = [(r["start"] + r["end"]) * 0.5 for r in doc["turns"]]
        index = EvidenceIndex(doc["turns"])
        for query, spans in zip(probe.queries, marks, strict=True):
            recorder = Capture(index)
            initial = answer(doc, query.question, m)
            answer(doc, query.question, m, reranker=recorder)
            old = [int(ref[1:]) - 1 for v in initial["items"] for ref in v["refs"]][:5]
            relevant = {
                i for i, t in enumerate(times) if any(r and r[0] <= t <= r[1] for r in spans)
            }
            rows = (
                recorder.rows
                if initial["intent"] == "excerpts" and old and set(old) <= recorder.rows.keys()
                else {}
            )
            yield number, old, rows, relevant, times


def scores(row, level):
    i = 16 + 8 * level
    return row[0] + 0.7 * row[i] + 0.30 * row[i + 4] + 0.4 * row[i + 7]


def pick(rows, times, level, spread, floor, first=None):
    values = {idx: scores(v, level) for idx, v in rows.items()}
    ranked = sorted(values, key=lambda i: -values[i])
    selected = [] if first is None else [first]
    for i in ranked:
        if values[i] < floor * values[ranked[0]]:
            break
        if i not in selected and all(abs(times[j] - times[i]) >= spread for j in selected):
            selected.append(i)
        if len(selected) == 5:
            break
    return selected + [i for i in ranked if i not in selected]


def analyze(data):
    out = defaultdict(Counter)
    for _, old, rows, relevant, times in data:
        choices = {"base": old}
        for kind in ("mid", "wide"):
            for seconds in (30, 60):
                for minimum in (0, 0.45, 0.65, 0.8):
                    for keep in (False, True):
                        name = f"{kind}-{seconds}-{minimum}" + ("-keep" if keep else "")
                        choices[name] = (
                            pick(
                                rows,
                                times,
                                1 if kind == "mid" else 2,
                                seconds,
                                minimum,
                                old[0] if keep else None,
                            )[: len(old)]
                            if rows
                            else old
                        )
        for name, proposed in choices.items():
            match, prior = (set(proposed) & relevant, set(old) & relevant)
            head, was = (set(proposed[:1]) & relevant, set(old[:1]) & relevant)
            out[name].update(
                first=bool(head),
                five=bool(match),
                gain=bool(match) and not prior,
                lost=bool(prior) and not match,
                head_loss=bool(was) and not head,
                head_gain=bool(head) and not was,
                refs=len(proposed),
                relevant=len(match),
                queries=1,
            )
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sample", choices=["train", "manual", "auto", "en_plus"])
    args = p.parse_args()
    file = REPORT / ("variants-" + args.sample + ".json")
    if file.exists():
        raise ValueError("prior result")
    result = analyze(train_cases() if args.sample == "train" else dev_cases(args.sample))
    with file.open("x") as f:
        json.dump(result, f, indent=2)
    for k, v in result.items():
        if k == "base" or ("-60-" in k and "keep" not in k):
            print(k, v["first"], v["five"], v["gain"], v["lost"], v["head_loss"], v["relevant"])
