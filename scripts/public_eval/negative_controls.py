"""Real-question wrong-meeting controls. These are NOT naturally unanswerable gold labels.

Construct pairs deterministically without reading either system's predictions.
A valid donor has evidence with at least two distinctive terms absent from the
target recording. Domain remains constant. This is a stress test, not precision.
"""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, fingerprint, minutes
from scripts.public_eval.sources import digest, records

_COMMON = set(
    "about where which there these would should could discussed discussion summarize statements different other following announced according professor topic question answered relevant answer whether something meeting committee latest specific has been included teacher teachers principal result problems regarding some their current people".split()
)


def anchors(text):
    found = set()
    for word in re.findall(r"[a-z]{5,}|[\u3400-\u9fff]{4,}", text.lower()):
        if word.isascii():
            if word not in _COMMON:
                found.add(word)
        else:
            found.update(word[i : i + 4] for i in range(len(word) - 3))
    return found


def controls(data):
    texts = [" ".join(t for _, t in r.turns).casefold() for r in data]
    all_terms = [anchors(text) for text in texts]
    df = Counter(t for items in all_terms for t in items)
    for i, r in enumerate(data):
        for j, q in enumerate(r.queries):
            specific = {
                t for t in anchors(q.question) & all_terms[i] if df[t] <= max(2, len(data) // 3)
            }
            if len(specific) < 2:
                continue
            choices = [k for k, s in enumerate(all_terms) if i != k and not specific & s]
            if not choices:
                continue
            k = min(choices, key=lambda n: digest(f"{r.uid}-{j}-{data[n].uid}"))
            yield i, j, k


def run(domain, split):
    data = list(records(domain, split))
    documents = {}
    items = []
    for donor, idx, target in controls(data):
        q = data[donor].queries[idx]
        if target not in documents:
            doc, _ = build(data[target])
            documents[target] = doc, minutes.local_minutes(doc)
        doc, summary = documents[target]
        result = minutes.answer(doc, q.question, summary)
        items.append(
            {
                "query": digest(f"{data[donor].uid}_{idx}")[:16],
                "meeting": data[target].uid,
                "insufficient": bool(result["insufficient"]),
                "intent": result["intent"],
            }
        )
    return {
        "pairs": len(items),
        "abstained": sum(r["insufficient"] for r in items),
        "intent_counts": dict(Counter(r["intent"] for r in items)),
        "selection": digest(str([(r["query"], r["meeting"]) for r in items])),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=["train", "dev", "test"], default="dev")
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    args = p.parse_args()
    if not args.run.isalnum() or (args.split == "test" and args.frozen != fingerprint()):
        p.error("freeze candidate before test")
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"controls-{args.split}.json").open("x", encoding="utf-8") as f:
        stats = {d: run(d, args.split) for d in ("mot", "committee", "academic", "vcsum")}
        json.dump(stats, f, indent=2)
        for name, row in stats.items():
            print(name, row["abstained"], row["pairs"])
