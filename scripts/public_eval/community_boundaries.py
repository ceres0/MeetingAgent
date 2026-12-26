"""Assess line boundaries, dates, lossless preservation, review warnings and atomic replay."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio import series
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.series_import import (
    Collection,
    SaveSelection,
    Selection,
    inspect_collection,
    preview_collection,
    save_collection,
    selected,
)
from meeting_agent.studio.sources import SourceError
from scripts.public_eval.collect import sha
from scripts.public_eval.community_archive import MANIFEST, PUBLIC, entries

RESULT = PUBLIC / "community-split.json"
TRUTH = ["community-boundaries", "community-external-first", "community-external-final"]
DATE_LINE = re.compile(
    r"^\s*(?:#+\s*)?(?:20\d\d\s*[-./年]\s*\d{1,2}\s*[-./月]\s*\d{1,2}|\d{1,2}月\d{1,2}日)"
)


def load(p):
    return json.loads(p.read_text("utf-8"))


def fingerprints():
    return {"manifest": sha(MANIFEST), **{k: sha(PUBLIC / (k + ".json")) for k in TRUTH}}


def labels():
    groups = {}
    for k in TRUTH:
        data = load(PUBLIC / (k + ".json"))
        if data.keys() & groups.keys():
            raise ValueError("duplicate reference")
        groups.update(data)
    return groups


def cuts(actual, prediction):
    return {
        "hits": len(actual & prediction),
        "misses": len(actual - prediction),
        "extra": len(prediction - actual),
        "exact": int(actual == prediction),
    }


def screen(entry, items):
    return Selection(
        **entry.model_dump(),
        meeting_timezone="Asia/Shanghai",
        picks=[{k: r[k] for k in ("first", "title", "meeting_date")} for r in items],
    )


def evaluate():
    targets = labels()
    result = {**fingerprints(), "detector": sha(Path(series.__file__)), "files": {}}
    controls = Counter()
    store = Store(":memory:")
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        for source in entries():
            if source.sidecar:
                controls.update(sidecar=1)
                continue
            if not source.collection:
                try:
                    proposal = series.sections(source.text())
                except SourceError as exc:
                    if exc.code != "invalid_text":
                        raise
                    controls.update(empty=1)
                    continue
                controls.update(
                    controls=1,
                    controls_split=int(len(proposal["sessions"]) > 1),
                    limited=int(proposal["limited"]),
                )
                continue
            gold = targets[source.key]
            original = source.text()
            lines = original.splitlines(keepends=True)
            truth = set(gold["starts"][1:])
            days = dict(zip(gold["starts"], gold["dates"], strict=True))
            naive = {i for i, v in enumerate(lines, 1) if i > 1 and DATE_LINE.match(v)}
            body = Collection(name=Path(source.path).name, content=original)
            items = inspect_collection(body)["sessions"]
            combined = "".join(row.parts[0].content for _, _, row in selected(screen(body, items)))
            if combined != original:
                raise ValueError("lost text")
            predicted = {r["first"] for r in items if r["first"] > 1}
            skipped = {
                r["heading"]
                for r in items
                if "possible_duplicate" in r["flags"] or "notice" in r["flags"]
            }
            keep = [r for r in items if r["heading"] not in skipped]
            preview = screen(body, keep)
            plan = preview_collection(store, "scope", preview)
            commit = SaveSelection(
                **preview.model_dump(),
                idempotency_key=source.key,
                preview_hash=plan["preview_hash"],
            )
            saved = save_collection(store, "scope", commit)
            again = save_collection(store, "scope", commit)
            if not again["replayed"] or again["meetings"] != saved["meetings"]:
                raise ValueError("batch replay")
            with store._connection() as db:
                for stored, part in zip(saved["meetings"], keep, strict=True):
                    text = db.execute(
                        "SELECT transcript FROM meetings WHERE workspace_id=? AND meeting_id=?",
                        ("scope", stored["meeting_id"]),
                    ).fetchone()[0]
                    if text != "".join(lines[part["first"] - 1 : part["last"]]):
                        raise ValueError("changed text")
            result["files"][source.key] = {
                "split": source.split,
                "lines": len(lines),
                "chars": len(original),
                "reference": len(days),
                "old": cuts(truth, set()),
                "naive": cuts(truth, naive),
                "current": cuts(truth, predicted),
                "date_correct": sum(
                    days.get(r["heading"]) == r["meeting_date"]
                    for r in items
                    if r["heading"] in days
                ),
                "known_dates": sum(v is not None for v in days.values()),
                "undated": sum(not r["meeting_date"] for r in items),
                "warnings": dict(Counter(f for r in items for f in r["flags"])),
                "excluded": sorted(skipped),
                "created": sum(r["created"] for r in saved["meetings"]),
                "replayed": len(again["meetings"]),
                "preserved": True,
            }
        with store._connection() as db:
            controls.update(saved=db.execute("SELECT count(*) FROM meetings").fetchone()[0])
    finally:
        store.close()
    result["controls"] = dict(controls)
    return result


def require(value):
    if not value:
        raise ValueError("collection result mismatch")


def check(result):
    truth = labels()
    require(fingerprints() == {k: result[k] for k in fingerprints()})
    require({e.key for e in entries() if e.collection} == truth.keys() == result["files"].keys())
    total = Counter()
    for key, row in result["files"].items():
        if row["split"] not in {"dev", "test", "external"}:
            raise ValueError("unrecognized source partition")
        t = truth[key]
        n = len(t["starts"])
        require(n == row["reference"] == len(t["dates"]))
        require(t["starts"] == sorted(set(t["starts"])))
        nskip = set(t.get("notices", [])) | set(map(int, t.get("repeat_of", {})))
        require(set(row["excluded"]) == nskip)
        for name in ["old", "naive", "current"]:
            arm = row[name]
            require(arm["hits"] + arm["misses"] == n - 1)
            require(arm["exact"] == int(not arm["misses"] and not arm["extra"]))
        require(row["current"]["exact"] and row["preserved"] and row["date_correct"] == n)
        require(row["known_dates"] + row["undated"] == n)
        require(row["created"] == row["replayed"] == n - len(nskip))
        total.update(
            files=1,
            records=n,
            created=row["created"],
            boundaries=row["current"]["hits"],
            naive_misses=row["naive"]["misses"],
            naive_extra=row["naive"]["extra"],
        )
    c = result["controls"]
    require(
        c["controls"] == 649
        and c["controls_split"] == 0
        and c["limited"] == 0
        and c["sidecar"] == 1
        and c["empty"] == 1
        and c["saved"] == total["created"]
    )
    print(dict(total))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.write or args.replay:
        measured = evaluate()
        check(measured)
        if args.write:
            with RESULT.open("x") as f:
                json.dump(measured, f, indent=2)
                f.write("\n")
        else:
            previous = load(RESULT)
            require(
                measured["files"] == previous["files"]
                and measured["controls"] == previous["controls"]
            )
    else:
        check(load(RESULT))
