"""Run the production preview and a reversible selection on public local recognition drafts."""

import argparse
import hashlib
import json
from collections import Counter

from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.term_edits import TermQuery, preview_terms
from meeting_agent.studio.transcript import Correction, correct, load_document
from scripts.public_eval.speech_drafts import DRAFTS
from scripts.public_eval.spoken import view
from scripts.public_eval.term_trials import (
    MODES,
    TRIALS,
    align,
    assess,
    material,
    seeds,
    split_words,
)


def locations(doc, query):
    found = []
    h = None
    while True:
        page = preview_terms(doc, query, len(found))
        if h and h != page["preview_hash"]:
            raise ValueError("preview changed")
        h = page["preview_hash"]
        found.extend(page["places"])
        if len(found) == page["total"]:
            break
        if not page["places"]:
            raise ValueError("stuck on a page")
    return found, h


def version(doc):
    return {"source_revision": doc["source_revision"], "base_revision": doc["revision"]}


def reversible(store, doc, query, selected, expected_hash):
    edit = Correction(
        **version(doc),
        kind="terms",
        target="meeting",
        idempotency_key="check",
        value=json.dumps(
            {
                "query": query.model_dump(),
                "selected": [{"ref": v["ref"], "start": v["start"]} for v in selected],
                "preview_hash": expected_hash,
            }
        ),
    )
    mid = doc["meeting_id"]
    for _ in range(2):
        if correct(store, "lab", mid, edit, "reviewer")["revision"] != 1:
            raise ValueError("edit replay")
    updated = load_document(store, "lab", mid)
    export = export_document(updated, None, [], Export(**version(updated), format="json"))
    exported = json.loads(export["content"])["turns"]
    for original, new, out in zip(doc["turns"], updated["turns"], exported, strict=True):
        text = original["text"]
        for spot in reversed(selected):
            if original["id"] == spot["ref"]:
                text = text[: spot["start"]] + query.replacement + text[spot["end"] :]
        if (
            out["text"] != text
            or new["text"] != text
            or any(
                original[k] != new[k] for k in ("quote", "start", "end", "id", "part", "speaker")
            )
            or out["timestamp_start"] != original["start"]
            or out["timestamp_end"] != original["end"]
        ):
            raise ValueError("unreviewed content or time changed")
    undo = Correction(
        **version(updated), kind="undo_terms", target="1", value="", idempotency_key="undo"
    )
    correct(store, "lab", mid, undo, "reviewer")
    restored = load_document(store, "lab", mid)
    if restored["turns"] != doc["turns"] or restored["revision"] != 2:
        raise ValueError("incomplete restoration")
    return Counter(
        verified=1, changed=len(selected), multi=int(len(selected) > 1), exported=len(exported)
    )


def verify_one(store, doc, ref, cues, zh):
    if [t["text"] for t in doc["turns"]] != [c.text for c in cues]:
        raise ValueError("import changed the text")
    a, b = split_words(ref, zh), split_words(cues, zh)
    reverse = align(a, b, ref, cues)
    coords = {(t.pos, p): i for i, t in enumerate(b) for p in range(t.start, t.end)}
    totals = Counter(files=1)
    example = None
    for seed in seeds(a, b, reverse, cues, zh):
        totals.update(seeds=1)
        query = TermQuery(source=seed.source, replacement="".join(seed.expected))
        choices, stamp = locations(doc, query)
        anchor = b[seed.lo].pos, b[seed.lo].start
        first = None
        following = []
        for spot in choices:
            row, offset = int(spot["ref"][1:]) - 1, spot["start"]
            if (row, offset) == anchor:
                first = spot
            if (row, offset) <= anchor:
                continue
            whole, _, flag = assess(a, b, reverse, seed, coords, row, offset)
            if not whole:
                totals.update(partial=1)
            totals.update(["places", flag])
            if flag == "consistent":
                following.append(spot)
        if not first:
            totals.update(excluded_seeds=1)
            continue
        if example is None or (following and len(example[1]) == 1):
            example = (query, [first, *following[:49]], stamp)
    if not example:
        raise ValueError("no eligible review")
    totals.update(reversible(store, doc, *example))
    return totals


def evaluate(lang, partition):
    store = Store(":memory:")
    digest = hashlib.sha256()
    total = Counter()
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        for k, ref, cues, stamp in material(lang, partition):
            digest.update(stamp.encode("utf-8"))
            mode = MODES[lang]
            packet = json.loads((DRAFTS / f"{k}-{mode}.json").read_text("utf-8"))
            doc, _ = view(store, k, mode, packet)
            total.update(verify_one(store, doc, ref, cues, lang == "zh"))
        with store._connection() as db:
            if db.execute("SELECT count(*) FROM tasks").fetchone()[0]:
                raise ValueError("unexpected task")
    finally:
        store.close()
    first = json.loads((TRIALS / f"{partition}-{lang}.json").read_text("utf-8"))
    if digest.hexdigest() != first["input"] or first["counts"]["seeds"] != total["seeds"]:
        raise ValueError("changed trial")
    return {"input": digest.hexdigest(), "counts": dict(total)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("partition", choices=["dev", "test"])
    p.add_argument("modes", nargs="+", choices=MODES)
    p.add_argument("--label", choices=["review", "revised"], default="review")
    args = p.parse_args()
    for k in args.modes:
        out = TRIALS / f"{args.label}-{args.partition}-{k}.json"
        if out.exists():
            raise ValueError("existing result")
        result = evaluate(k, args.partition)
        with out.open("x") as f:
            json.dump(result, f, indent=2)
        print(args.partition, k, result["counts"], flush=True)


if __name__ == "__main__":
    main()
