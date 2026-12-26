"""Historical briefing probe. Use paired annual and individual files without private records."""

import argparse
import hashlib
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.continuity import Agenda, brief
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake
from meeting_agent.studio.transcript import load_document
from scripts.public_eval.community_topics import MANIFEST, ROOT, Y, blocks, cases, key, refs, sha

RECORDS = ROOT / "brief"
SPACE = "replay"
FIELDS = ("title", "outcome", "pending")
COUNTS = {"dev": 343, "test": 380}


def insert(store, project, identifier, body, day):
    payload = Intake(
        project_id=project,
        meeting_date=day,
        parts=[{"name": identifier + ".md", "format": "text", "content": body}],
    )
    request = ImportRequest(
        **payload.model_dump(),
        preview_hash=ingest(store, SPACE, payload)["preview_hash"],
        idempotency_key=identifier,
    )
    result = ingest(store, SPACE, request)
    if not result["created"]:
        raise ValueError("unexpected duplicate")
    return load_document(store, SPACE, result["meeting_id"])


def prepare(store):
    reference = refs()
    project = store.create_project(SPACE, "Architecture")["project_id"]
    docs = {}
    prompts = []
    for split in COUNTS:
        for source, _, lines, annual in cases(split):
            days = [d for d, rows in reference.items() if rows == annual]
            if len(days) != 1:
                raise ValueError("archive reference")
            doc = insert(store, project, source.key, "".join(lines), days[0])
            mid = doc["meeting_id"]
            docs[mid] = doc
            offsets = [0]
            for line in lines:
                offsets.append(offsets[-1] + len(line))
            for local, target in zip(blocks(lines), annual, strict=True):
                if target["title"] != local["title"]:
                    raise ValueError("topic title differs")
                name = local["title"]
                locations = {"title": (local["line"], name)}
                for label in ("outcome", "pending"):
                    if not target["fields"].get(label):
                        continue
                    i, v = local["fields"][label][0]
                    if key(v) != key(target["fields"][label][0][1]):
                        raise ValueError("field alignment")
                    locations[label] = (i, v)
                gold = {}
                for label, (idx, value) in locations.items():
                    offset = offsets[idx] + lines[idx].index(value)
                    anchor = next(
                        (t for t in doc["turns"] if t["char_start"] <= offset < t["char_end"]), None
                    )
                    if not anchor:
                        raise ValueError("missing anchor")
                    gold[label] = (anchor["id"], key(value)[:32])
                prompts.append((split, source.blob, mid, name, gold))
    if len(docs) != 136:
        raise ValueError("wrong archive size")
    return project, docs, prompts


def evaluate(store, data, split, arm):
    project, docs, prompts = data
    digest = hashlib.sha256()
    c = Counter()
    for subset, blob, mid, title, gold in prompts:
        if split != subset:
            continue
        digest.update(json.dumps([blob, title, gold], sort_keys=True).encode())
        options = {"project_id": project, "topics": [title[:160].strip()]}
        if arm in {"manual", "selected"}:
            options.update(meeting_ids=[mid])
        if arm in {"broader", "selected"}:
            options.update(include_history=True)
        if arm == "recent":
            options.update(include_history=False)
        result = brief(store, SPACE, Agenda(**options))
        meetings = {m["meeting_id"] for m in result["meetings"]}
        rows = result["topics"][0]["evidence"]
        if len(rows) > 12 or any(t["meeting_id"] not in meetings for t in rows):
            raise ValueError("budget or scope")
        if "meeting_ids" in options and meetings != {mid}:
            raise ValueError("manual scope")
        ours = [v for v in rows if v["meeting_id"] == mid]
        c.update(
            questions=1,
            reviewed=len(meetings),
            clipped=int(len(title) > 160),
            selected=int(mid in meetings),
            source=int(bool(ours)),
            first_source=int(bool(rows) and rows[0]["meeting_id"] == mid),
            missed=int(not rows),
            displayed=len(rows),
        )
        for k in FIELDS:
            if k not in gold:
                continue
            ref, expected = gold[k]
            linked = [v for v in ours if v["ref"] == ref]
            c.update(
                {
                    k: 1,
                    k + "_linked": int(bool(linked)),
                    k + "_visible": int(any(expected in key(v["text"]) for v in linked)),
                }
            )
        if c["questions"] % 100 == 0:
            print(split, arm, "progress", c["questions"], flush=True)
    if c["questions"] != COUNTS[split]:
        raise ValueError("incomplete question set")
    return {
        "topics": digest.hexdigest(),
        "manifest": sha(MANIFEST),
        "annual": sha(Y),
        "meetings": len(docs),
        "counts": dict(c),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument(
        "arms", nargs="+", choices=["original", "manual", "selected", "recent", "broader"]
    )
    p.add_argument("--split", choices=["dev", "test", "both"], default="both")
    args = p.parse_args()
    if not re.fullmatch("[0-9a-z]{1,24}", args.label):
        raise ValueError("label")
    RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        store = Store(Path(directory) / "topics.sqlite")
        try:
            with store._connection() as db:
                db.executescript(SCHEMA)
            data = prepare(store)
            for split in COUNTS if args.split == "both" else [args.split]:
                for arm in args.arms:
                    dest = RECORDS / f"{args.label}-{split}-{arm}.json"
                    if dest.exists():
                        raise ValueError("previous run")
                    result = evaluate(store, data, split, arm)
                    with dest.open("x") as f:
                        json.dump(result, f, indent=2)
                    print(args.label, split, arm, result["counts"], flush=True)
        finally:
            store.close()


if __name__ == "__main__":
    main()
