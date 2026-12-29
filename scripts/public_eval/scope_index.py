"""Inventory new CNINFO issuers before any of their documents are opened."""

import argparse
from calendar import monthrange
from collections import Counter, defaultdict
from pathlib import Path

from scripts.public_eval import anchor_index as last
from scripts.public_eval import balance_index, balance_pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

HOME = last.HOME.parent / "scope-v1"
CACHE = HOME / "catalogue"
RECORD = PUBLIC / "scope-index.json"
URLS = PUBLIC / "scope-sources.json"


def order(key):
    return sha(("scope/issuers/1/" + key).encode())


def pages():
    for year in range(2021, 2027):
        for month in range(1, 13):
            first = f"{year:04d}-{month:02d}"
            end = min("2026-12-28", first + "-" + str(monthrange(year, month)[1]))
            for number in range(11, 17):
                yield f"{first}-p{number}", first + "-01", end, number


def discover():
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with client() as session:
        for key, start, end, page in pages():
            dest = CACHE / (key + ".json")
            if not dest.exists():
                item = last.fetch(session, start, end, page)
                save(dest, item)
                print(key, len(item["rows"]), flush=True)


def earlier():
    codes, names, text, ids = balance_index.earlier()
    remaining = []
    blocked = set(balance_pdf.urls())
    found = set()
    for key, digest in load(balance_index.RECORD)["receipts"].items():
        page = load(balance_index.CACHE / (key + ".json"))
        require(page["source"] == digest, "previous listing changed")
        remaining.extend(page["rows"])
    for code, name, path in remaining:
        if last.HOST + path in blocked:
            codes.add(code)
            names.add(name)
            ids.add(Path(path).stem)
            found.add(last.HOST + path)
    require(found == blocked, "missing prior issuer")
    return codes, names, text, ids


def inventory():
    codes, names, text, ids = earlier()
    candidates = defaultdict(set)
    receipts = {}
    counts = Counter()
    for key, *_ in pages():
        row = load(CACHE / (key + ".json"))
        receipts[key] = row["source"]
        for code, name, path in row["rows"]:
            counts["total"] += 1
            require(last.LINK.fullmatch(path) and len(code) == 6 and code.isdigit(), "invalid row")
            if (
                code in codes
                or code in text
                or name in names
                or name in text
                or Path(path).stem in ids
            ):
                counts["used"] += 1
            else:
                candidates[code].add((last.HOST + path, name))
    chosen = []
    firms = set()
    for c in sorted(candidates, key=order):
        url, label = min(candidates[c], key=lambda x: (order(x[0]), x[1]))
        if label not in firms:
            chosen.append(url)
            firms.add(label)
        else:
            counts["same_name"] += 1
        if len(chosen) == 420:
            break
    chosen.sort()
    require(chosen and len(chosen) == len({Path(x).stem for x in chosen}), "reused source")
    return dict(
        previous=sha(balance_index.RECORD.read_bytes()),
        receipts=receipts,
        counts=counts,
        blocked=len(codes),
        eligible=len(candidates),
        selected=len(chosen),
        urls=sha(canonical(chosen)),
    ), chosen


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--list", action="store_true")
    p.add_argument("--register", action="store_true")
    args = p.parse_args()
    if args.list:
        discover()
    a, b = inventory()
    if args.register:
        require(not RECORD.exists() and not URLS.exists(), "previously registered")
        save(URLS, b)
        save(RECORD, a)
    require(load(RECORD) == a and load(URLS) == b, "different sample")
    print({k: v for k, v in a.items() if k != "receipts"})
