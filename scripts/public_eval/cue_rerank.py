"""Compare review rankings at the same per-meeting budget on labelled training folds."""

import argparse
import json
import math
import re
from collections import Counter

from meeting_agent.studio import promises
from meeting_agent.studio.promise_weights import COEFFICIENTS, THRESHOLD
from scripts.public_eval.linear import logistic
from scripts.public_eval.mrda import dataset
from scripts.public_eval.score import build
from scripts.public_eval.speech_data import ROOT

FOLDER = ROOT / "scores/rank"


def extras(turns, candidates):
    rows = {}
    text = [promises.lexical(t["text"]) for t in turns]
    for i, base in candidates.items():
        current = text[i]
        left = text[i - 1] if i and turns[i - 1].get("part") == turns[i].get("part") else ""
        right = (
            text[i + 1]
            if i + 1 < len(text) and turns[i + 1].get("part") == turns[i].get("part")
            else ""
        )
        clean = re.sub(r"\b(?:um|uh|ah|er|yeah|well|actually|okay|basically)\b", "", current)
        clean = " ".join(clean.split())
        volunteered = bool(
            re.search(r"\bi (?:ll|will|am going to|m going to|m gonna|am gonna|plan to)\b", clean)
        )
        offered = bool(
            re.search(r"\b(?:i can|let me|i could|i would be|i d be|i m happy|i d like)\b", clean)
        )
        future = bool(
            re.search(
                r"\b(?:tomorrow|next (?:week|month|meeting|time)|monday|friday|tonight|by the end|before the|after the|this week|later|soon)\b",
                clean,
            )
        )
        transfer = bool(
            re.search(
                r"\b(?:e mail|email|give|bring|hand|send|pass|deliver|show|meet|ask|forward|contact|call|put|tell|remind|report|share|let (?:them|you|him|her) know|circulate|update|post|make sure|get back)\b",
                clean,
            )
        )
        output = bool(
            re.search(
                r"\b(?:files?|paper|notes|write|finish|run|report|prepare|organize|install|publish|check|provide|implement|data|list|update|code|fix|see if|look into|figure out|collect)\b",
                clean,
            )
        )
        here = bool(
            re.search(
                r"\b(?:talk about|next slide|through this|start with|give you an|today i|let me just|i ll just say|i ll be|i ll show|now i|i can see|explain|say|hear|i think that)\b",
                clean,
            )
        )
        response = bool(
            re.search(
                r"\b(?:thanks|great|sounds good|why don t you|please do|okay|right|sure|cool|good)\b",
                right,
            )
        )
        prompt = bool(
            re.search(
                r"\b(?:will you|could you|can you|let s|do you|did you|please|would you|who s going|who will|how about|have to|why don t|should we)\b",
                left,
            )
        )
        recent = bool(re.search(r"\b(?:i ll|we ll|let me|i will|we will|i can)\b", left))
        early = clean.startswith(("i ll ", "i will ", "i can ", "let me ", "we ll ", "we will "))
        collective = bool(re.search(r"\bwe (?:ll|will|re gonna|re going)\b", clean))
        noun = bool(re.search(r"\b(?:it|that|this|them|those|something)\b", clean))
        recipient = bool(
            re.search(r"\b(?:you|him|her|them|everybody|everyone|people|all of us)\b", clean)
        )
        explicit = bool(
            re.search(
                r"\bi (?:will|can|ll|m gonna|m going to) (?:try|do|send|ask|give|make|get|go|write|check|show|look|see|take|have|bring|put|report|contact|find|schedule|distribute)\b",
                clean,
            )
        )
        strong = bool(
            re.search(
                r"\b(?:i (?:ll|will) (?:do|take|handle|look into|check|try|work on)|i have to|i need to|i can do|my responsibility|we ll have|count on|leave it)\b",
                clean,
            )
        )
        weak = bool(
            re.search(
                r"\b(?:suppose|might|would be|would have|it would|if we|if you|see whether|wish|know|feel|hear|guess|imagine|maybe we)\b",
                clean,
            )
        )
        future_context = bool(
            re.search(
                r"\b(?:deadline|by then|next week|tomorrow|later today|schedule|next meeting)\b",
                left + " " + right,
            )
        )
        repetition = len(re.findall(r"\b(?:i ll|i will|we will|we ll)\b", clean)) >= 2
        weight = min(len(clean.split()) / 16, 1)
        closing = i / max(1, len(text)) > 0.78
        rows[i] = [
            *base,
            volunteered,
            offered,
            future,
            transfer,
            output,
            here,
            response,
            prompt,
            recent,
            early,
            collective,
            noun,
            recipient,
            explicit,
            strong,
            weak,
            future_context,
            repetition,
            weight,
            closing,
            volunteered and early,
            volunteered and here,
            volunteered and future,
            volunteered and output,
            volunteered and transfer,
            volunteered and noun,
            volunteered and response,
            volunteered and recipient,
            offered and early,
            offered and prompt,
            offered and transfer,
            offered and output,
            offered and future,
            transfer and recipient,
            transfer and output,
            transfer and collective,
            collective and future,
            collective and closing,
            future and output,
            early and noun,
            early and response,
            prompt and response,
        ]
    return rows


WIDTH = len(COEFFICIENTS) - 1


def samples(split):
    from meeting_agent.studio.minutes import local_minutes

    for j, record in enumerate(sorted(dataset(split), key=lambda r: r.uid)):
        doc, mapping = build(record)
        turns = doc["turns"]
        refs = {ref for a in local_minutes(doc)["actions"] for ref in a["refs"]}
        positions = [mapping[t["id"]] for t in turns]
        claimed = {i for i, t in enumerate(turns) if t["id"] in refs}
        raw = promises.evidence(turns)
        feats = extras(turns, raw)
        yield (j % 5, positions, record.labels["actions"], record.labels["ignore"], claimed, feats)


def fit(data, kind):
    x = []
    y = []
    for _, positions, actual, ignored, _, rows in data:
        active = {i: v for i, v in rows.items() if positions[i] not in ignored}
        if kind == "pair":
            # Compare with same-meeting negatives deterministically, including
            # harder cases scored positively by the fixed semantic features.
            pos = [v for i, v in active.items() if positions[i] in actual]
            neg = [v for i, v in active.items() if positions[i] not in actual]
            for left in pos:
                for right in neg[:: max(1, len(neg) // 20)]:
                    delta = [float(a) - float(b) for a, b in zip(left, right, strict=True)]
                    x.extend((delta, [-v for v in delta]))
                    y.extend((1, 0))
        else:
            for i, v in active.items():
                x.append(v[:WIDTH] if kind == "base" else v)
                y.append(int(positions[i] in actual))
                if kind == "blind":
                    x.append([*v[:34], False, False, *v[36:]])
                    y.append(y[-1])
    return logistic(x, y)


def review(rows, models, claimed):
    base = promises.score({i: r[:WIDTH] for i, r in rows.items()}, models["base"])
    chosen = promises.choose(base, THRESHOLD, claimed)
    n = len(chosen)
    result = {"base": chosen}
    for model in ("point", "pair", "blind"):
        scores = promises.score(rows, models[model])
        for weight in (1.0, 0.5):

            def logit(s):
                return math.log(max(1e-9, s) / max(1e-9, 1 - s))

            ranking = {
                i: weight * logit(s) + (1 - weight) * logit(base[i]) for i, s in scores.items()
            }
            result[model + ("" if weight == 1 else "_mix")] = [
                i for i in sorted(ranking, key=lambda i, vals=ranking: -vals[i]) if i not in claimed
            ][:n]
    return result


def evaluate(totals, data, models):
    for _, positions, actual, ignored, claimed, rows in data:
        by_method = review(rows, models, claimed)
        for name, chosen in by_method.items():
            items = {positions[i] for i in chosen} - ignored
            baseline = {positions[i] for i in by_method["base"]} - ignored
            stats = totals.setdefault(name, Counter())
            stats.update(
                files=1,
                displayed=len(chosen),
                scored=len(items),
                marked=len(actual),
                matches=len(items & actual),
                gained=len((items - baseline) & actual),
                lost=len((baseline - items) & actual),
                found_at_least_one=int(bool(items & actual)),
                coverage=len({positions[i] for i in rows if i not in claimed} & actual),
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["train", "dev", "test", "external"])
    args = p.parse_args()
    FOLDER.mkdir(mode=0o700, exist_ok=True, parents=True)
    target = FOLDER / (args.split + ".json")
    if target.exists():
        raise ValueError("do not overwrite an earlier run")
    data = list(samples(args.split))
    scores = {}
    if args.split == "train":
        for fold in range(5):
            train = [v for v in data if v[0] != fold]
            check = [v for v in data if v[0] == fold]
            models = {key: fit(train, key) for key in ["base", "point", "pair", "blind"]}
            evaluate(scores, check, models)
        models = {key: fit(data, key) for key in ["base", "point", "pair", "blind"]}
        if models["base"] != list(COEFFICIENTS):
            raise ValueError("unmatched baseline fit")
        with (FOLDER / "weights.json").open("x") as f:
            json.dump(models, f)
    else:
        models = json.loads((FOLDER / "weights.json").read_text())
        evaluate(scores, data, models)
    with target.open("x") as f:
        json.dump(scores, f, indent=2)
    for k, r in scores.items():
        print(k, r["matches"], r["scored"], r["gained"], r["lost"], r["found_at_least_one"])


if __name__ == "__main__":
    main()
