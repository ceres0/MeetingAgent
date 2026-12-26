"""First-page retrieval across 417 approved public archive sections in a disposable database."""

import argparse
import hashlib
import json
import re
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.continuity import Search, search
from meeting_agent.studio.series_import import (
    Collection,
    SaveSelection,
    inspect_collection,
    preview_collection,
    save_collection,
)
from meeting_agent.studio.transcript import load_document
from scripts.public_eval.collect import sha
from scripts.public_eval.community_archive import MANIFEST, ROOT, entries
from scripts.public_eval.community_boundaries import labels, screen
from scripts.public_eval.community_topics import Y, blocks, cases, refs

RESULTS = ROOT / "search"
SCOPE = "public-replay"


def build(store):
    truth = labels()
    architecture = set(json.loads(Y.read_text()))
    with store._connection() as db:
        db.executescript(SCHEMA)
    stored = {}
    lookup = {}
    projects = {}
    for source in entries():
        if not source.collection:
            continue
        family = source.source
        if family not in projects:
            projects[family] = store.create_project(SCOPE, family)["project_id"]
        archive = Collection(name=Path(source.path).name, content=source.text())
        rows = inspect_collection(archive)["sessions"]
        selected = [
            r for r in rows if not {"possible_duplicate", "notice"}.intersection(r["flags"])
        ]
        selection = screen(archive, selected)
        selection.project_id = projects[family]
        proposal = preview_collection(store, SCOPE, selection)
        result = save_collection(
            store,
            SCOPE,
            SaveSelection(
                **selection.model_dump(),
                preview_hash=proposal["preview_hash"],
                idempotency_key=source.key,
            ),
        )
        original = truth[source.key]
        days = dict(zip(original["starts"], original["dates"], strict=True))
        for n, (item, picked) in enumerate(zip(result["meetings"], selected, strict=True)):
            key = source.key + "-" + str(n)
            day = days[picked["heading"]]
            mid = item["meeting_id"]
            if not item["created"] or mid in stored:
                raise ValueError("duplicate")
            doc = load_document(store, SCOPE, mid)
            stored[mid] = (key, doc)
            if source.key in architecture:
                if day in lookup:
                    raise ValueError("duplicate architecture day")
                lookup[day] = mid
    if len(stored) != 417:
        raise ValueError("wrong size")
    return stored, lookup


def passage(doc):
    """A suffix of the longest non-URL turn. Prefer one far beyond the excerpt limit."""
    rows = [t["text"].strip() for t in doc["turns"] if t["text"].strip()]
    items = [v for v in rows if not re.search(r"://|www\.|@", v)] or rows
    value = max(items, key=len)
    return value[-24:].strip(), len(value) > 344


def probes(stored, lookup, name):
    if name in {"dev", "test"}:
        yearly = refs()
        for _, _, lines, annual in cases(name):
            days = [k for k, v in yearly.items() if annual == v]
            if len(days) != 1:
                raise ValueError("ambiguous archive section")
            for heading, record in zip(blocks(lines), annual, strict=True):
                if heading["title"] != record["title"]:
                    raise ValueError("disagreeing title")
                full = heading["title"]
                yield lookup[days[0]], full[:200].strip(), len(full) > 200, False
    elif name == "excerpt":
        for mid, (_, doc) in stored.items():
            prompt, late = passage(doc)
            yield mid, prompt, False, late
    elif name == "absent":
        for n in range(24):
            yield None, f"ARCHIVETEST-{9510031 + n}", False, False


def percentile(times, p):
    return round(sorted(times)[int((len(times) - 1) * p)], 2)


def walk_archive(store, scope, request):
    """Optimistic upper bound if a reader paged to the end and kept exact matches."""
    rows = []
    checked = 0
    limit = None
    while limit is None or checked < limit:
        page = search(store, scope, request.model_copy(update={"offset": checked}))
        limit = page["total"]
        checked += page["checked"]
        if not page["checked"] or checked > limit:
            raise ValueError("invalid page")
        rows.extend(v for v in page["meetings"] if v["exact"])
    return {"meetings": rows, "checked": checked}


def product_search(store, scope, request):
    return search(store, scope, Search(query=request.query, mode="exact"))


def measure(store, stored, lookup, name, run):
    c = Counter()
    times = []
    sig = hashlib.sha256()
    documents = {
        mid: "\n".join(t["text"] for t in d["turns"]).casefold() for mid, (_, d) in stored.items()
    }
    inputs = set()
    for mid, prompt, cut, late in probes(stored, lookup, name):
        identity = stored[mid][0] if mid else None
        sig.update(json.dumps([identity, prompt]).encode())
        word = prompt.casefold()
        inputs.add(word)
        matches = {k for k, text in documents.items() if word in text}
        if not mid and matches:
            raise ValueError("invalid missing control")
        start = time.perf_counter()
        response = run(store, SCOPE, Search(query=prompt))
        times.append((time.perf_counter() - start) * 1000)
        items = response["meetings"]
        exact = {v["meeting_id"] for v in items if v["exact"]}
        if any(v["meeting_id"] not in stored for v in items):
            raise ValueError("out of scope")
        row = next((v for v in items if v["meeting_id"] == mid), None)
        shown = (row or {}).get("hits", [])
        visible = any(word in t["text"].casefold() for t in shown)
        marked = False
        if shown:
            by_id = {t["id"]: t["text"] for t in stored[mid][1]["turns"]}
            for v in shown:
                if v.get("highlight") and v.get("position"):
                    a, b = v["highlight"], v["position"]
                    f = v["text"][a["start"] : a["end"]]
                    if f.casefold() != word or f != by_id[v["ref"]][b["start"] : b["end"]]:
                        raise ValueError("misplaced highlight")
                    marked = True
        hit = mid is not None and mid in exact
        first = bool(hit and items[0]["meeting_id"] == mid)
        c.update(
            queries=1,
            clipped=int(cut),
            late=int(late),
            first=int(first),
            exact_target=int(hit),
            seen=int(bool(row)),
            visible=int(visible),
            marked=int(marked),
            hidden=int(hit and not visible),
            late_visible=int(late and visible),
            empty=int(not items),
            complete=int(response["checked"] == len(stored)),
            ambiguous=int(len(matches) > 1),
            available=int(mid in matches),
            expected=len(matches),
            literal=len(matches & exact),
            reported=len(exact),
            rows=len(items),
        )
        if c["queries"] % 100 == 0:
            print(name, "queries", c["queries"], flush=True)
    c["unique_inputs"] = len(inputs)
    return {
        "fingerprint": sig.hexdigest(),
        "counts": dict(c),
        "milliseconds": {
            "first": round(times[0], 2),
            "median": round(statistics.median(times), 2),
            "p95": percentile(times, 0.95),
            "max": round(max(times), 2),
        },
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("sets", nargs="+", choices=["dev", "test", "excerpt", "absent"])
    p.add_argument("--inspect", action="store_true")
    p.add_argument("--exact", action="store_true", help="use the current exact-search UI mode")
    p.add_argument("--walk", action="store_true", help="simulate opening all 1.27 pages")
    args = p.parse_args()
    if not re.fullmatch("[a-z0-9]{1,30}", args.label):
        raise ValueError("label")
    RESULTS.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory() as directory:
        store = Store(Path(directory) / "replay.sqlite")
        try:
            stored, lookup = build(store)
            print(
                "created",
                len(stored),
                "turns",
                sum(len(v["turns"]) for _, v in stored.values()),
                flush=True,
            )
            for name in args.sets:
                dest = RESULTS / f"{args.label}-{name}.json"
                if args.inspect:
                    questions = list(probes(stored, lookup, name))
                    print(
                        name,
                        len(questions),
                        sum(int(r[2]) for r in questions),
                        sum(int(r[3]) for r in questions),
                    )
                    continue
                if dest.exists():
                    raise ValueError("prior result")
                v = measure(
                    store,
                    stored,
                    lookup,
                    name,
                    walk_archive if args.walk else product_search if args.exact else search,
                )
                v.update(
                    version=__version__, manifest=sha(MANIFEST), links=sha(Y), files=len(stored)
                )
                with dest.open("x") as f:
                    json.dump(v, f, indent=2)
                print(name, v["counts"], v["milliseconds"], flush=True)
        finally:
            store.close()


if __name__ == "__main__":
    main()
