"""Check conversational cues against the independent ICSI manual dialogue-act layer."""

import argparse
import json
from collections import Counter

from meeting_agent.studio.promises import choose, evidence, score
from scripts.public_eval.collect import HOME
from scripts.public_eval.linear import logistic
from scripts.public_eval.mrda import PARTITIONS, dataset
from scripts.public_eval.score import build, fingerprint, minutes


def cases(split):
    for order, r in enumerate(sorted(dataset(split), key=lambda item: item.uid)):
        d, mapping = build(r)
        turns = d["turns"]
        pos = [mapping[t["id"]] for t in turns]
        ignored = r.labels["ignore"]
        actual = r.labels["actions"]
        result = minutes.local_minutes(d)
        baseline = {ref for a in result["actions"] for ref in a["refs"]}
        claimed = {i for i, t in enumerate(turns) if t["id"] in baseline}
        features = evidence(turns)
        if "review_cues" in result:
            from meeting_agent.studio.promise_weights import COEFFICIENTS, THRESHOLD

            expected = choose(score(features, COEFFICIENTS), THRESHOLD, claimed)
            assert [r["ref"] for r in result["review_cues"]] == [turns[i]["id"] for i in expected]
        yield (order % 5, pos, actual, ignored, claimed, features)


def fit(corpus):
    X = []
    y = []
    for _, pos, actual, ignored, _, features in corpus:
        for i, v in features.items():
            if pos[i] in ignored:
                continue
            X.append(v)
            y.append(int(pos[i] in actual))
    return logistic(X, y)


def add(stats, sources, actual, ignored):
    proposed = sources - ignored
    stats.update(
        records=1,
        proposed=len(proposed),
        tp=len(proposed & actual),
        marked=len(actual),
        excluded=len(ignored & sources),
    )


def summarize(c):
    return {
        **c,
        "mean": round(c["proposed"] / c["records"], 3),
        "precision": round(c["tp"] / max(1, c["proposed"]), 5),
        "recall": round(c["tp"] / max(1, c["marked"]), 5),
        "f1": round(2 * c["tp"] / max(1, c["marked"] + c["proposed"]), 5),
    }


def optimize(data):
    grid = [i / 100 for i in range(5, 66, 5)]
    outputs = {t: Counter() for t in grid}
    for fold in range(5):
        beta = fit([r for r in data if r[0] != fold])
        for which, pos, actual, ignored, claimed, features in data:
            if which != fold:
                continue
            scores = score(features, beta)
            for threshold in grid:
                add(
                    outputs[threshold],
                    {pos[i] for i in choose(scores, threshold, claimed)},
                    actual,
                    ignored,
                )
    table = [{"threshold": t, **summarize(c)} for t, c in outputs.items()]
    feasible = [r for r in table if r["precision"] >= 0.35 and r["mean"] <= 5]
    best = max(feasible, key=lambda r: (r["f1"], r["precision"])) if feasible else None
    return {
        "folds": [sum(r[0] == i for r in data) for i in range(5)],
        "grid": table,
        "winner": best,
    }


def evaluate(data, beta, threshold):
    outcomes = {k: Counter() for k in ("actions", "all_modals", "future", "review", "combined")}
    for _, pos, actual, ignored, claimed, features in data:
        scores = score(features, beta)
        extras = choose(scores, threshold, claimed)
        policies = {
            "actions": claimed,
            "all_modals": features,
            "future": [i for i, row in features.items() if row[4] or row[5]],
            "review": extras,
            "combined": set(extras) | claimed,
        }
        for mode, pred in policies.items():
            add(outcomes[mode], {pos[i] for i in pred}, actual, ignored)
    return {k: summarize(v) for k, v in outcomes.items()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--train", action="store_true")
    p.add_argument("--split", choices=PARTITIONS, default="train")
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    args = p.parse_args()
    if not args.run.isalnum() or (
        args.split in ("test", "external") and args.frozen != fingerprint()
    ):
        p.error("choose a safe run name and freeze before testing")
    if args.train and args.split != "train":
        p.error("only the training split is available for fitting")
    dest = HOME / "runs" / args.run
    dest.mkdir(exist_ok=True, parents=True)
    data = list(cases(args.split))
    if args.train:
        result = optimize(data)
        print(result["winner"])
        with (dest / "promise-search.json").open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
        if not result["winner"]:
            return
        beta = fit(data)
        threshold = result["winner"]["threshold"]
        with (dest / "promise_weights.py").open("x") as f:
            f.write(
                '"""Public ICSI training subset only. See scripts/public_eval/promises_study.py."""\n\n'
            )
            f.write("THRESHOLD = " + str(threshold) + "\n")
            f.write("COEFFICIENTS = (\n" + "".join(f"    {w},\n" for w in beta) + ")\n")
    else:
        from meeting_agent.studio.promise_weights import COEFFICIENTS, THRESHOLD

        beta, threshold = COEFFICIENTS, THRESHOLD
    record = {"split": args.split, "code": fingerprint(), "scores": evaluate(data, beta, threshold)}
    with (dest / f"promises-{args.split}.json").open("x") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    print(record["scores"])


if __name__ == "__main__":
    main()
