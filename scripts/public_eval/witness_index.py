"""A final issuer-disjoint cohort using later catalogue pages and earlier time periods."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import exchange_pdf, link_pdf
from scripts.public_eval import link_index as prior
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RECORD = PUBLIC / "witness-index.json"
LIST = PUBLIC / "witness-pdf.json"
HOME = prior.HOME.parent / "witness-v1"
CACHE = HOME / "index"


def pages():
    for year in range(2020, 2027):
        for half in (1, 2):
            start = f"{year}-01-01" if half == 1 else f"{year}-07-01"
            end = f"{year}-06-30" if half == 1 else min("2026-12-28", f"{year}-12-31")
            lo = 1 if year < 2022 else 7
            for page in range(lo, lo + 6):
                yield f"{year}-{half}-{page}", start, end, page


def rank(key):
    return sha(("final-exchanges/" + key).encode())


def select():
    old_codes, names, past, blocked = prior.sources()
    notices = set(link_pdf.urls())
    excluded = set(blocked) | {exchange_pdf.identity(url)[1] for url in notices}
    inputs = load(prior.RECORD)
    old = {}
    known = {}
    for k, digest in inputs["receipts"].items():
        record = load(prior.CACHE / (k + ".json"))
        require(record["source"] == digest, "different earlier catalogue")
        old[k] = record
        for code, name, path in record["rows"]:
            if prior.old.HOST + path in notices:
                old_codes.add(code)
                names.add(name)
                known[path] = code
    require(len(set(known.values())) == len(notices), "prior issuers missing")
    counts = Counter()
    refs = {}
    candidates = defaultdict(set)
    for key, *_ in pages():
        require(key not in old, "repeated query")
        record = load(CACHE / (key + ".json"))
        refs[key] = record["source"]
        old[key] = record
    for notice in old.values():
        for code, name, path in notice["rows"]:
            counts["total"] += 1
            if (
                code in old_codes
                or name in names
                or code in past
                or name in past
                or Path(path).stem in excluded
            ):
                counts["excluded"] += 1
                continue
            candidates[code].add(prior.old.HOST + path)
    chosen = sorted(candidates, key=rank)[:240]
    urls = sorted(min(candidates[k], key=rank) for k in chosen)
    require(
        0 < len(chosen) == len(set(urls)) and not notices & set(urls),
        "empty or duplicate selection",
    )
    result = dict(
        previous=sha(prior.RECORD.read_bytes()),
        term=prior.TERM,
        counts=dict(counts),
        codes=len(old_codes),
        eligible=len(candidates),
        selected=len(chosen),
        receipts=refs,
        urls=sha(canonical(urls)),
    )
    save(LIST, urls)
    save(RECORD, result)
    print({k: v for k, v in result.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--list", action="store_true")
    if p.parse_args().list:
        with patch.multiple(prior, CACHE=CACHE, pages=pages):
            prior.discover()
    select()
