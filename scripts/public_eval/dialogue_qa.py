"""Measure the echo of real questions, answer positions and controlled wrong-meeting probes."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date

from scripts.public_eval.collect import HOME
from scripts.public_eval.negative_controls import controls
from scripts.public_eval.press import meetings, short
from scripts.public_eval.score import build, fingerprint, minutes, ref_scores
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write


def grade(doc, summary, projection, question, lower, upper, asked):
    a = minutes.answer(doc, question, summary)
    predicted = [projection[ref] for item in a["items"] for ref in item["refs"]]
    good = ref_scores(predicted, [(lower, upper)])
    return {
        "count": 1,
        "hit1": good["hit1"],
        "hit5": good["hit5"],
        "rr5": good["rr5"],
        "no_answer": int(a["insufficient"]),
        "self_at_one": int(asked and bool(predicted) and predicted[0] == lower - 1),
        "linked_reply": int(any("prompt_ref" in item for item in a["items"])),
    }


def evaluate(split):
    observed = defaultdict(Counter)
    subset = {}
    signature = []
    daily = {}
    for include in [True, False]:
        for r in meetings(split, with_questions=include):
            doc, projection = build(r)
            summary = minutes.local_minutes(doc)
            one = defaultdict(Counter)
            for q in r.queries:
                ((start, end),) = q.spans
                queries = {"full" if include else "no_question": q.question}
                if include and (part := short(q.question)):
                    queries["short"] = part
                for key, value in queries.items():
                    result = grade(doc, summary, projection, value, start, end, include)
                    observed[key].update(result)
                    one[key].update(result)
            slot = daily.setdefault(r.uid, {})
            for key, val in one.items():
                slot[key] = dict(val)
            if not include:
                subset[r.uid] = (r, doc, summary)
    bank = [value[0] for value in subset.values()]
    pressure = Counter()
    for source, index, other in controls(bank):
        q = bank[source].queries[index]
        _, doc, summary = subset[bank[other].uid]
        reply = minutes.answer(doc, q.question, summary)
        pressure.update(count=1, abstained=int(reply["insufficient"]))
        signature.append([source, index, other])
    # A real question with an explicit meeting month added. The target archive
    # is the preceding year's same month. No matching question in the input.
    prior = defaultdict(list)
    for r in meetings(
        "train" if split == "train" else "dev" if split == "test" else "train", with_questions=False
    ):
        prior[r.date[:7]].append(r)
    outdated = Counter()
    index_cache = {}
    for r in bank:
        day = date.fromisoformat(r.date)
        key = f"{day.year - 1}-{day.month:02}"
        candidates = prior.get(key, [])
        if len(candidates) != 1:
            continue
        old = candidates[0]
        if old.uid not in index_cache:
            d, _ = build(old)
            index_cache[old.uid] = d, minutes.local_minutes(d)
        doc, summary = index_cache[old.uid]
        when = f"{day.year}年{day.month}月"
        if when in "".join(t["text"] for t in doc["turns"]):
            continue
        for i, q in enumerate(r.queries):
            # Rotate equivalent forms by record index; all are controls.
            prefix = [
                f"{when}的发布会上，",
                f"请看{day.isoformat()}这场会议，",
                f"在{when}的例会上，",
            ][i % 3]
            answer = minutes.answer(doc, prefix + q.question, summary)
            outdated.update(
                count=1,
                abstained=int(answer["insufficient"]),
                explained=int(answer["intent"] == "different_meeting"),
            )
            signature.append([r.uid, old.uid, i])
    return {
        "stats": {k: dict(v) for k, v in observed.items()},
        "paired_controls": dict(pressure),
        "wrong_period": dict(outdated),
        "selection": digest(json.dumps(signature)),
        "groups": daily,
        "split": split,
        "code": fingerprint(),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--split", choices=["train", "dev", "test"], required=True)
    p.add_argument("--frozen")
    args = p.parse_args()
    if (
        not args.run.isalnum()
        or (args.split == "test" and args.frozen != fingerprint())
        or (args.frozen and args.frozen != fingerprint())
    ):
        p.error("freeze the intended candidate and provide a run name")
    dest = HOME / "runs" / args.run
    dest.mkdir(exist_ok=True, parents=True)
    result = evaluate(args.split)
    for stats in result["stats"].values():
        stats["mrr5"] = round(stats.pop("rr5") / stats["count"], 6)
    write(dest / f"dialogue-{args.split}.json", result)
    result.pop("groups")
    print(result)
