"""One pinned domain per collection. Only the first local attempt selects available files."""

import argparse
import json
import re

import httpx

from scripts.public_eval.blind_sources import PUBLIC, WORK, grab, load
from scripts.public_eval.field_archive import client, fetch

KINDS = ("committee", "issuer")
MANIFEST = PUBLIC / "support-archive.json"


def identifiers(kind):
    picked = load(PUBLIC / ("support-" + kind + ".json"))
    if kind == "committee":
        if len(picked) != 84 or any(
            not date.startswith("2024-") or not re.fullmatch(r"113\d{4,5}_\d{5}", code)
            for date, code in picked
        ):
            raise ValueError("wrong meeting year or count")
        picked = [k for _, k in picked]
    elif (
        any(
            not re.fullmatch(
                r"https://static\.cninfo\.com\.cn/finalpage/2026-(?:09|10)-\d{2}/\d{10}\.[pP][dD][fF]",
                v,
            )
            for v in picked
        )
        or len(picked) > 180
    ):
        raise ValueError("unexpected corporate sources")
    if len(picked) != len(set(picked)):
        raise ValueError("duplicate source")
    return picked


def download(kind, first):
    dest = WORK / f"support-raw-{kind}.json"
    if first and (dest.exists() or MANIFEST.exists()):
        raise ValueError("preserve original source selection")
    known = {} if first else load(MANIFEST)[kind]
    records = {}
    (WORK / "meetings").mkdir(exist_ok=True, parents=True, mode=0o700)
    with client() as c:
        for i, source in enumerate(identifiers(kind)):
            expected = known.get(source)
            if expected and len(expected) != 64:
                records[source] = expected
                continue
            try:
                records[source] = (
                    grab(c, source, True, expected)
                    if kind == "committee"
                    else fetch(c, "ir", source, expected)
                )
            except (ValueError, httpx.HTTPError) as exc:
                if not first:
                    raise
                records[source] = type(exc).__name__
            if i % 12 == 11:
                print(kind, i + 1, flush=True)
    if not first and records != known:
        raise ValueError("changed manifest")
    dest.write_text(json.dumps(records, sort_keys=True, indent=2) + "\n")
    print(
        kind,
        "verified",
        sum(len(v) == 64 for v in records.values()),
        "of",
        len(records),
        flush=True,
    )


def freeze():
    data = {k: load(WORK / f"support-raw-{k}.json") for k in KINDS}
    for k, records in data.items():
        if set(identifiers(k)) != records.keys():
            raise ValueError("unmatched inputs")
    if MANIFEST.exists() and data != load(MANIFEST):
        raise ValueError("source changed")
    MANIFEST.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", choices=KINDS)
    p.add_argument("--first", action="store_true")
    args = p.parse_args()
    if args.fetch:
        download(args.fetch, args.first)
    else:
        freeze()
