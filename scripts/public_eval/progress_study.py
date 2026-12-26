"""Replay progress discussions using only explicit assignments from earlier public chats.

Inject the previous task rows at the read boundary. No claim is made that the
original task had been approved in this product or that the reported status is true.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date
from unittest.mock import patch

from meeting_agent.studio import followups
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, fingerprint
from scripts.public_eval.series import records
from scripts.public_eval.sources import digest

DECLARATION = re.compile(r"^#action\s+@?([\w.\-]+)[:,]?\s+(?:to\s+)?(.{4,200})$", re.I)
RESPONSE = re.compile(
    r"\b(?:done|ongoing|finished|complete[d]?|did|progress|sent|pending|blocked|working on|haven't|not yet|still|postponed|waiting|ordered)\b",
    re.I,
)
CITATION = re.compile(r"^(?:>|»|\u201c|\")")


def tasks_for(history, now):
    first = {}
    for r, d in history:
        age = (date.fromisoformat(now.date) - date.fromisoformat(r.date)).days
        if not 1 <= age <= 60:
            continue
        for t in d["turns"]:
            if not (m := DECLARATION.fullmatch(t["text"])):
                continue
            owner, title = m.groups()
            key = (owner.casefold(), followups.normalize(title))
            first[key] = {
                "archived": False,
                "meeting_id": r.uid,
                "meeting_date": r.date,
                "meeting_title": "Meeting",
                "status": "open",
                "condition_unresolved": False,
                "task_id": digest(r.uid + t["id"])[:20],
                "owner": owner,
                "title": title,
                "version": 1,
            }
    return list(first.values())


def evaluate(split):
    scores = Counter()
    history = defaultdict(list)
    signature = []
    for r in sorted(records(split), key=lambda x: (x.date, x.key)):
        d, _ = build(r)
        channel = r.key.split(".")[0]
        key = channel + r.date[:4]
        d.update(meeting_id=r.uid, project_id=channel)
        tasks = tasks_for(history[key], r)
        history[key].append((r, d))
        scores.update(
            meetings=1, declared=len(r.labels["actions"]), prior_task_meeting_pairs=len(tasks)
        )
        with patch.object(followups, "task_rows", return_value=tasks):
            hits = followups._leads(None, "example", d, "viewer")
        found = {lead["task_id"]: lead for lead in hits}
        scores["leads"] += len(hits)
        scores["suggestions"] += sum(bool(t.get("suggested")) for t in hits)
        turns = d["turns"]
        for task in tasks:
            title = followups.normalize(task["title"])
            matches = [i for i, t in enumerate(turns) if title in followups.normalize(t["text"])]
            if not matches:
                continue
            scores["repeated"] += 1
            i = matches[-1]
            quoted = turns[i]
            if not CITATION.match(quoted["text"]) or i + 1 >= len(turns):
                continue
            scores["quoted"] += 1
            next_turn = turns[i + 1]
            if not RESPONSE.search(next_turn["text"]) or next_turn["text"].startswith(("#", ">")):
                continue
            scores["status_pairs"] += 1
            owner = task["owner"].casefold() == (next_turn["speaker"] or "").casefold()
            scores["owner_replies"] += int(owner)
            lead = found.get(task["task_id"], {})
            complete = {quoted["id"], next_turn["id"]} <= set(lead.get("refs", []))
            scores["both_refs"] += int(complete)
            scores["both_texts"] += int(
                quoted["text"] in str(lead) and next_turn["text"] in str(lead)
            )
            scores["proposed_to_confirm"] += int(bool(lead.get("suggested")))
            scores["proposed_cross_speaker"] += int(not owner and bool(lead.get("suggested")))
            signature.append((r.uid, task["task_id"], i))
    return {"code": fingerprint(), "counts": dict(scores), "signature": digest(repr(signature))}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--split", choices=["train", "dev", "test"], required=True)
    p.add_argument("--frozen")
    args = p.parse_args()
    if not args.run.isalnum() or (args.split == "test" and fingerprint() != args.frozen):
        p.error("choose a safe name and freeze before test")
    directory = HOME / "runs" / args.run
    directory.mkdir(parents=True, exist_ok=True)
    result = evaluate(args.split)
    print(result)
    with (directory / f"progress-{args.split}.json").open("x") as f:
        json.dump(result, f, indent=2)
