"""Batch six independent ticket lookups and change typed identifiers without surfacing text."""

import argparse
import json
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from meeting_agent.studio.continuity import Search, search
from scripts.public_eval.brief_issues import (
    RECORDS,
    REV,
    SCHEMA,
    SPACE,
    Agenda,
    Store,
    brief,
    mentions,
    prepare,
    prompt,
)


def series(store, pid, batch):
    request = Agenda(project_id=pid, topics=batch, include_history=True)
    d = brief(store, SPACE, request)
    if (
        len(d["meetings"]) > 24
        or len(d["scope"]["historical"]) > 12
        or any(len(t["evidence"]) > 12 for t in d["topics"])
    ):
        raise ValueError("unstable budget")
    if [t["title"] for t in d["topics"]] != batch:
        raise ValueError("changed topics")
    return d


def batches(rows):
    return [rows[i : i + 6] for i in range(0, len(rows), 6)]


def review_more(store, pid, identifier, targets):
    offset = 0
    result = set()
    while True:
        matches = search(
            store,
            SPACE,
            Search(query=prompt(identifier), project_id=pid, offset=offset, mode="exact"),
        )
        for m in matches["meetings"]:
            if m["meeting_id"] not in targets:
                continue
            if any(identifier in mentions(hit["text"]) for hit in m["hits"]):
                result.add(m["meeting_id"])
        if not matches["has_more"]:
            break
        offset += 40
        if offset >= matches["matched"]:
            raise ValueError("bad paging")
    return result, offset // 40 + 1


def evaluate(store, data, split, *, drill):
    projects, expected, documents, _, _ = data
    gold = expected[split]
    by_group = defaultdict(list)
    for family, identifier in gold:
        by_group[family].append(identifier)
    metrics = Counter()
    for family, keys in sorted(by_group.items()):
        pid = projects[family]
        keys.sort(key=lambda k: (-len(gold[family, k]), k))
        for batch in batches(keys):
            d = series(store, pid, [prompt(k) for k in batch])
            metrics.update(
                batches=1,
                six=int(len(batch) == 6),
                maximum=int(len(d["scope"]["historical"]) == 12),
            )
            for identifier, t in zip(batch, d["topics"], strict=True):
                references = gold[family, identifier]
                found = set()
                for v in t["evidence"]:
                    m = v["meeting_id"]
                    if (
                        identifier in mentions(v["text"])
                        and m in references
                        and identifier in mentions(documents[m][v["ref"]])
                    ):
                        found.add(m)
                    elif v["kind"] == "reference_short" and prompt(identifier) in v["text"].lower():
                        metrics.update(short_only=1)
                    else:
                        metrics.update(other=1)
                if drill:
                    complete = set(found)
                    if t["more_records"] > 0:
                        more, pages = review_more(store, pid, identifier, references)
                        metrics.update(offers=1, requests=pages, additional=len(more - found))
                        complete.update(more)
                    metrics.update(after_drill=len(complete))
                metrics.update(
                    targets=1,
                    repeated=int(len(references) > 1),
                    latest=int(references[-1] in found),
                    first=int(references[0] in found),
                    both=int(len(references) > 1 and {references[0], references[-1]} <= found),
                    total=len(references),
                    visible=len(found),
                    empty=int(not t["evidence"]),
                )
        controls = {k[:-1] + (k[-1][:-1],) for k in keys if len(k[-1]) >= 2}
        trimmed = sorted(controls - set(keys))
        # A repository name that never appears in any original group. Keep the real issue number.
        alternate = sorted({("counterexample-owner", "unlisted-project", k[2]) for k in keys})
        if any(k in keys for k in alternate):
            raise ValueError("existing control")
        for label, values in (("truncated", trimmed), ("wrong_repository", alternate)):
            for batch in batches(values):
                d = series(store, pid, [prompt(k) for k in batch])
                for topic in d["topics"]:
                    metrics.update({label: 1, label + "_returned": int(bool(topic["evidence"]))})
    return dict(metrics)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--label", choices=["first", "final"], default="first")
    args = p.parse_args()
    RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = RECORDS / f"batches-{args.label}.json"
    if out.exists():
        raise ValueError("prior trial")
    with tempfile.TemporaryDirectory() as directory:
        store = Store(Path(directory) / "archive.sqlite")
        try:
            with store._connection() as db:
                db.executescript(SCHEMA)
            data = prepare(store)
            result = {"source": REV, "fingerprint": data[-1]}
            for split in ("dev", "test"):
                result[split] = evaluate(store, data, split, drill=args.label == "final")
                print(split, result[split], flush=True)
            with out.open("x") as f:
                json.dump(result, f, indent=2)
        finally:
            store.close()


if __name__ == "__main__":
    main()
