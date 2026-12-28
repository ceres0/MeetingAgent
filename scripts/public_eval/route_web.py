"""Pin new public Q&A pages. Reuse the verified answer parser and local cache."""

import argparse
import json
import re
from collections import Counter

import httpx

from scripts.public_eval.enterprise_archive import (
    LONG_MANIFEST,
    MANIFEST,
    PUBLIC,
    SAMPLES,
    WORK,
    canonical,
    load,
    read_page,
)
from scripts.public_eval.field_archive import client

HOME = WORK.parent / "route-v1"
URLS = PUBLIC / "route-web.json"
PINS = PUBLIC / "route-web-archive.json"
LAYOUT = SAMPLES | {"1452012298349846528", "1432688123852103680", "914076097060253696"}


def source_ids():
    ids = load(URLS)
    old = LAYOUT | set(load(MANIFEST)["web"]) | set(load(LONG_MANIFEST)["web"])
    if (
        not 1 <= len(ids) <= 420
        or ids != sorted(set(ids))
        or set(ids) & old
        or any(not re.fullmatch(r"\d{15,22}", s) for s in ids)
    ):
        raise ValueError("unverified or repeated public sources")
    return ids


def fetch(first):
    ids = source_ids()
    if first and PINS.exists():
        raise ValueError("preserve original retrieval")
    HOME.mkdir(exist_ok=True, mode=0o700, parents=True)
    (WORK / "pages").mkdir(exist_ok=True, mode=0o700, parents=True)
    spool = HOME / "web-files.json"
    rows = load(spool) if first and spool.exists() else {}
    previous = {} if first else load(PINS)
    with client() as c:
        for i, ident in enumerate(ids, 1):
            if ident in rows:
                continue
            stamp = previous.get(ident)
            if stamp and len(stamp) != 64:
                rows[ident] = stamp
                continue
            try:
                rows[ident] = read_page(c, ident, stamp)
            except (httpx.HTTPError, ValueError, UnicodeError) as exc:
                if not first:
                    raise
                rows[ident] = (
                    str(exc)
                    if str(exc) in {"date", "identity", "no_answer", "large", "not_html"}
                    else type(exc).__name__
                )
            if first:
                spool.write_bytes(canonical(rows))
            if i % 20 == 0:
                print(i, Counter("ok" if len(v) == 64 else v for v in rows.values()), flush=True)
    if set(rows) != set(ids) or (not first and rows != previous):
        raise ValueError("source drift")
    if first:
        with PINS.open("x") as f:
            json.dump(rows, f, sort_keys=True, indent=2)
            f.write("\n")
    print("web", len(rows), sum(len(x) == 64 for x in rows.values()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--first", action="store_true")
    fetch(p.parse_args().first)
