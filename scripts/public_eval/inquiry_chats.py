"""Replay non-tracker tasks in public text meetings. No progress is written."""

import argparse
import json
import re
import tempfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from meeting_agent.storage import Conflict, Store
from meeting_agent.studio.actions import Confirmation, Plan, confirm_tasks, preview_tasks
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.inquiry import Inquiry, investigate
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake
from meeting_agent.studio.transcript import load_document
from scripts.public_eval.claim_cases import WORK
from scripts.public_eval.inquiry_chat_archive import FOLDER, MANIFEST, url_for
from scripts.public_eval.progress_study import CITATION, DECLARATION, RESPONSE
from scripts.public_eval.score import projection
from scripts.public_eval.series import records
from scripts.public_eval.sources import _IRC, chat_record, digest, sha

SPACE = "chat-eval"
STAR = re.compile(r"^\d\d:\d\d:\d\d \* ([^\s]+)\s+(.+)$")


def batch(split):
    if split != "extra":
        for name in ("train", "dev", "test"):
            yield from records(name)
        return
    for name, expected in json.loads(MANIFEST.read_text())["files"].items():
        url_for(name)
        if sha(FOLDER / name) != expected:
            raise ValueError("log changed")
        yield chat_record(FOLDER / name, "debian", name.split(".")[0], split)


def compact(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def reference(title, rows):
    name = compact(title)
    matching = [i for i, x in enumerate(rows) if x and name in compact(x[2])]
    if not matching:
        return None, None
    last = matching[-1]
    prompt = rows[last][2]
    if CITATION.match(prompt) and last + 1 < len(rows) and (reply := rows[last + 1]):
        if RESPONSE.search(reply[2]) and not reply[2].startswith(("#", ">")):
            return last, last + 1
    return last, None


def replay(store, series, counts, signature, strict):
    pid = store.create_project(SPACE, "Public text")["project_id"]
    active = {}
    for record in sorted(series, key=lambda r: (r.date, r.key)):
        p = Intake(project_id=pid, **record.payload())
        inbound = ImportRequest(
            **p.model_dump(),
            preview_hash=ingest(store, SPACE, p)["preview_hash"],
            idempotency_key=record.uid,
        )
        mid = ingest(store, SPACE, inbound)["meeting_id"]
        doc = load_document(store, SPACE, mid)
        mapping = projection(record, doc)
        raw = [
            _IRC.match(line) or (STAR.match(line) if strict else None) for _, line in record.turns
        ]
        day = date.fromisoformat(record.date)
        counts.update(meetings=1)
        signature.append([record.uid, record.text_hash])
        for tid, start, origin, owner, title in active.values():
            if not 1 <= (day - start).days <= 60:
                continue
            target, reply = reference(title, raw)
            q = Inquiry(project_id=pid, task_id=tid, meeting_ids=[origin, mid], max_steps=5)
            result = investigate(store, SPACE, q)
            (finding,) = result["findings"]
            hits = finding["evidence"]
            seen = {mapping[h["ref"]] for h in hits if h["meeting_id"] == mid}
            replies = {
                mapping[h["ref"]] for h in hits if h["meeting_id"] == mid and h["kind"] == "reply"
            }
            counts.update(
                queries=1,
                repeated=int(target is not None),
                found=int(target in seen),
                unexpected=int(target is None and bool(seen)),
                steps=len(result["trace"]),
                paired=int(reply is not None),
                context=int(reply is not None and {target, reply} <= seen),
                reply_owner=int(reply is not None and raw[reply][1].casefold() == owner.casefold()),
                other_context=int(bool(replies) and reply not in replies),
                reported=int(finding["verdict"] == "reported"),
                unverified=int(finding["verdict"] == "unverified"),
            )
            if finding["version"] != 1 or finding["task_id"] != tid:
                raise ValueError("task state changed")
        for i, line in enumerate(raw):
            if not line or not (spec := DECLARATION.fullmatch(line[2])):
                continue
            counts["declarations"] += 1
            owner, title = spec.groups()
            if strict and (record.owners.get(i) or "").casefold() != owner.casefold():
                counts["no_named_speaker"] += 1
                continue
            ref = next((v for v, pos in mapping.items() if pos == i), None)
            if not ref:
                counts["no_anchor"] += 1
                continue
            try:
                plan = Plan(
                    source_revision=doc["source_revision"],
                    base_revision=0,
                    items=[{"title": title, "refs": [ref], "owner": owner}],
                )
                preview = preview_tasks(store, SPACE, mid, plan, "replay")
                if preview.get("separate"):
                    counts["separate"] += 1
                    continue
                approved = Confirmation(
                    **plan.model_dump(), preview_hash=preview["preview_hash"], decision="approve"
                )
                tid = confirm_tasks(store, SPACE, mid, approved, "replay")["task_ids"][0]
            except (Conflict, ValidationError):
                counts["unapproved"] += 1
                continue
            active[owner.casefold(), compact(title)] = (tid, day, mid, owner, title)
            counts.update(approved=1)


def study(split, strict=False):
    groups = defaultdict(list)
    for d in batch(split):
        groups[d.key.split(".")[0], d.date[:4]].append(d)
    counts = Counter()
    key = []
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "chat.db")
        try:
            with store._connection() as db:
                db.executescript(SCHEMA)
            for _, group in sorted(groups.items()):
                replay(store, group, counts, key, strict)
            with store._connection() as db:
                if db.execute("SELECT COUNT(*) FROM task_progress WHERE version>1").fetchone()[0]:
                    raise ValueError("unexpected progress")
        finally:
            store.close()
    return {"counts": dict(counts), "fingerprint": digest(json.dumps(sorted(key)))}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["previous", "extra"])
    p.add_argument("arm", choices=["initial", "revised"])
    p.add_argument("--strict", action="store_true")
    opts = p.parse_args()
    label = "strict" if opts.strict else "chat"
    path = WORK / f"{label}-{opts.split}-{opts.arm}.json"
    result = study(opts.split, opts.strict)
    print(result, flush=True)
    if path.exists() and json.loads(path.read_text()) != result:
        raise ValueError("earlier run differs")
    path.write_text(json.dumps(result))
