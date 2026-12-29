"""Known answers from attributed quotations, plus an explicitly separate perturbation.

These are controlled attribution probes, not sampled model paraphrases.
The negative swaps only who is said to have uttered the very same words.
"""

from collections import Counter
from statistics import median

from scripts.public_eval.exchange_readers import HOME, PUBLIC, examples, load, save
from scripts.public_eval.exchange_wire import key, source

CALIBRATION = PUBLIC / "exchange-controls.json"


def midpoint(values, truth):
    return (
        median(x for x, y in zip(values, truth, strict=True) if y)
        + median(x for x, y in zip(values, truth, strict=True) if not y)
    ) / 2


def evaluate(name):
    data = load(HOME / ("known-reader-" + name) / "result.json")
    cases = examples()
    if [v["key"] for v in cases] != [k for k, _, _ in data["rows"]]:
        raise ValueError("control mismatch")
    truth = [int(v["correct"]) for v in cases]
    values = [(a + b) / 2 for _, a, b in data["rows"]]
    known = [x["kind"] for x in cases]
    # Leave out the entire scenario. Both paraphrases and all five
    # interventions on a pair of actors move together.
    held = []
    for n in range(0, len(values), 10):
        c = midpoint(values[:n] + values[n + 10 :], truth[:n] + truth[n + 10 :])
        held.extend(y > c for y in values[n : n + 10])

    def counts(votes):
        return {
            "n": len(truth),
            "correct": sum(a == t for a, t in zip(votes, truth, strict=True)),
            "by_kind": {
                k: sum(a == t for a, t, j in zip(votes, truth, known, strict=True) if j == k)
                for k in sorted(set(known))
            },
            "matrix": dict(
                Counter(str(t) + str(int(a)) for a, t in zip(votes, truth, strict=True))
            ),
        }

    return {
        "zero": counts([x > 0 for x in values]),
        "grouped": counts(held),
        "cut": midpoint(values, truth),
        "pair_order": sum(a > b for a, b in zip(values[::2], values[1::2], strict=True)),
        "tokens": data["tokens"],
        "calls": data["calls"],
        "ms": data["ms"],
    }


def direct(row):
    """Ground truth is the speaker/source relationship, not the meaning of the quote."""
    turns = row[-1]
    candidates = [
        (i, actor, text)
        for i, (actor, text) in enumerate(turns, 1)
        if len(text) >= 12
        and sum(text in t for _, t in turns) == 1
        and "「" not in text
        and "」" not in text
    ]
    if not candidates:
        return
    i, actor, phrase = min(candidates, key=lambda x: (abs(len(x[2]) - 39), key(x[2])))
    other = next((sp for sp, v in turns if sp != actor and v != phrase), None)
    if not other:
        return
    # Keep original punctuation, language and speaker labels. Use a neutral
    # reporting verb even for questions; authorship is unambiguous.
    for who in (actor, other):
        yield {
            "key": key(row[0] + who),
            "turns": turns,
            "refs": [i],
            "claim": who + "说：「" + phrase + "」",
            "correct": who == actor,
        }


def cases(stage):
    return sorted((v for r in source(stage) for v in direct(r)), key=lambda item: item["key"])


if __name__ == "__main__":
    results = {k: evaluate(k) for k in ("min", "q35")}
    print(results)
    save(CALIBRATION, results)
