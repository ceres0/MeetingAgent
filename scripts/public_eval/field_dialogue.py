"""Retain published question turns and test whether the answer is the question itself."""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.field_qa import corpus
from scripts.public_eval.score import build, fingerprint, minutes, ref_scores
from scripts.public_eval.sources import Probe, Record, digest
from scripts.public_eval.summarize import write

SOURCES = [
    "media-dev",
    "media-test",
    "hk-dev",
    "hk-test",
    "extra-test",
    "hk2-test",
    "briefing-dev",
    "briefing-test",
    "briefing-later",
    "earlier-test",
    "recovered-test",
    "stats-dev",
    "stats-test",
    "environment",
    "history-test",
]


def role_record(r):
    prompts = []
    turns = []
    answers = []
    cursor = 0
    for j, q in enumerate(r.queries, 1):
        ((start, end),) = q.spans
        if start != cursor:
            raise ValueError("unexpected gap in assigned responses")
        prompts.append(len(turns))
        # Distinguish consecutive questioners even if both are called "reporter".
        turns.append((f"提问方{j}", q.question))
        first = len(turns)
        turns.extend(r.turns[start : end + 1])
        answers.append(Probe(q.question, ((first, len(turns) - 1),)))
        cursor = end + 1
    if cursor != len(r.turns):
        raise ValueError("not all response text was used")
    return Record(
        r.corpus, r.split, r.key, r.group, turns, answers, date=r.date
    ).validate(), prompts


def suffix(q):
    pieces = re.findall(r"[^。！？?!]+[?？]", q)
    if len(pieces) < 2:
        return None
    return next((s.strip() for s in reversed(pieces[1:]) if len(s.strip()) >= 8), None)


def inspect(doc, projection, summary, question, spans, prompts):
    result = minutes.answer(doc, question, summary)
    refs = [projection[key] for item in result["items"] for key in item["refs"]]
    scores = ref_scores(refs, spans)
    return {
        "n": 1,
        "first": scores["hit1"],
        "five": scores["hit5"],
        "empty": int(result["insufficient"]),
        "prompt_first": int(bool(refs) and refs[0] in prompts),
        "prompt_any": int(bool(prompts.intersection(refs))),
    }


def assess(source):
    totals = {"full": Counter(), "suffix": Counter(), "removed": Counter()}
    signature = []
    records, _ = corpus(source)
    for raw in records:
        r, where = role_record(raw)
        doc, mapping = build(r)
        summary = minutes.local_minutes(doc)
        prompts = set(where)
        # Hide the complete reply to one question per document. Keep the next
        # person's question: adjacency alone must not fabricate a response.
        remove = min(range(len(r.queries)), key=lambda j: digest(r.uid + ":" + str(j)))
        for j, q in enumerate(r.queries):
            part = suffix(q.question)
            signature.append([r.uid, j, q.spans, digest(q.question), digest(part or ""), remove])
            totals["full"].update(inspect(doc, mapping, summary, q.question, q.spans, prompts))
            if part:
                totals["suffix"].update(inspect(doc, mapping, summary, part, q.spans, prompts))
            if j == remove:
                ((start, end),) = q.spans
                hidden = {
                    **doc,
                    "turns": [t for t in doc["turns"] if not start <= mapping[t["id"]] <= end],
                }
                totals["removed"].update(
                    inspect(
                        hidden, mapping, minutes.local_minutes(hidden), q.question, q.spans, prompts
                    )
                )
        signature.append(digest(json.dumps(r.turns, ensure_ascii=False)))
    return {
        "source": source,
        "code": fingerprint(),
        "records": len(records),
        "signature": digest(str(signature)),
        "counts": {k: dict(v) for k, v in totals.items()},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sets", choices=SOURCES, nargs="+", default=SOURCES)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    args = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or args.frozen != fingerprint():
        p.error("freeze before testing")
    out = OUT / args.run
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for source in args.sets:
        data = assess(source)
        if data["code"] != args.frozen:
            raise ValueError("changed during execution")
        write(out / f"dialogue-{source}.json", data)
        print(
            source,
            [
                [m.get(k, 0) for k in ("n", "first", "prompt_first", "empty")]
                for m in data["counts"].values()
            ],
            flush=True,
        )
