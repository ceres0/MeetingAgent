"""Replay actual public ticket lookups, plus missing suffixes, in separate local projects."""

import argparse
import hashlib
import json
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.continuity import Search, search
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake
from scripts.public_eval.archive_search import RESULTS, SCOPE
from scripts.public_eval.receipt_study import pinned, read

TICKET = re.compile(r"\bACTION-\d+\b", re.I)


def setup(store):
    scopes = {}
    tests = defaultdict(lambda: defaultdict(set))
    digest = hashlib.sha256()
    for group in ("i18n", "apa"):
        all_ids = set()
        scopes[group] = store.create_project(SCOPE, group)["project_id"]
        for meta, path in sorted(pinned(group), key=lambda row: row[1].name):
            events = read(path)
            if not events:
                continue
            payload = Intake(
                project_id=scopes[group],
                parts=[{"format": "html", "name": path.name, "content": path.read_text("utf-8")}],
            )
            spec = ImportRequest(
                **payload.model_dump(),
                preview_hash=ingest(store, SCOPE, payload)["preview_hash"],
                idempotency_key=meta["sha256"],
            )
            actual = ingest(store, SCOPE, spec)
            if not actual["created"]:
                raise ValueError("duplicate event")
            mid = actual["meeting_id"]
            all_ids.add(mid)
            for _, _, text in events:
                for key in TICKET.findall(text):
                    tests[group][key.upper()].add(mid)
            digest.update(meta["sha256"].encode())
        if len(all_ids) != {"i18n": 163, "apa": 152}[group]:
            raise ValueError("invalid archive")
        tests[group][""] = all_ids
    return scopes, tests, digest.hexdigest()


def group_result(store, scopes, tests, group):
    counts = Counter()
    expected = tests[group]
    valid = expected[""]
    keys = sorted(k for k in expected if k)
    suffixes = {k[:-1] for k in keys if k[:-1] not in keys and k[:-1][-1].isdigit()}
    for key in [*keys, *sorted(suffixes)]:
        is_absent = key in suffixes
        targets = expected.get(key, set())
        found = set()
        pointed = set()
        offset = 0
        while True:
            result = search(
                store,
                SCOPE,
                Search(query=key, project_id=scopes[group], mode="exact", offset=offset),
            )
            if result["checked"] != len(valid):
                raise ValueError("unexpected scope")
            for row in result["meetings"]:
                mid = row["meeting_id"]
                if mid not in valid or mid in found:
                    raise ValueError("out of scope or repeated record")
                found.add(mid)
                if any(key in {k.upper() for k in TICKET.findall(t["text"])} for t in row["hits"]):
                    pointed.add(mid)
            if not result["has_more"]:
                break
            offset += 40
            if offset > len(valid):
                raise ValueError("invalid pagination")
        if is_absent:
            counts.update(
                truncated=1, truncated_with_hit=int(bool(found)), truncated_results=len(found)
            )
        else:
            counts.update(
                identifiers=1,
                expected=len(targets),
                found=len(found & targets),
                linked=len(pointed & targets),
                extra=len(found - targets),
                covered=int(targets <= found),
            )
    return {**counts, "files": len(valid)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=["prefix", "identifier"])
    args = p.parse_args()
    RESULTS.mkdir(exist_ok=True, parents=True, mode=0o700)
    dst = RESULTS / f"receipts-{args.label}.json"
    if dst.exists():
        raise ValueError("existing comparison")
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "search.sqlite")
        try:
            with store._connection() as db:
                db.executescript(SCHEMA)
            scopes, tests, stamp = setup(store)
            summary = {"inputs": stamp}
            for group in scopes:
                r = group_result(store, scopes, tests, group)
                summary[group] = r
                print(group, r, flush=True)
            with dst.open("x") as f:
                json.dump(summary, f, indent=2)
        finally:
            store.close()


if __name__ == "__main__":
    main()
