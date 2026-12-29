"""Acquire only the commitments of the ninth catalogue. Do not add replacement issuers."""

import argparse
from functools import lru_cache

from scripts.public_eval import (
    anchor_index,
    anchor_pdf,
    balance_index,
    balance_pdf,
    clause_pdf,
    confirm_pdf,
    exchange_pdf,
    link_pdf,
    owner_pdf,
    scope_index,
    witness_pdf,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

URLS = scope_index.URLS
PINS = PUBLIC / "scope-pdf-archive.json"
HOME = scope_index.HOME
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "f769b4c6a2c37fbbf76c4eaeddad864e026b58124c2665a50cd79d7f137cbf29"


@lru_cache(maxsize=1)
def urls():
    require(sha(URLS.read_bytes()) == INDEX_SHA, "URL list changed")
    sources = load(URLS)
    numbers = {exchange_pdf.identity(url)[1] for url in sources}
    before = {
        exchange_pdf.identity(url)[1]
        for url in clause_pdf.urls() + anchor_pdf.urls() + balance_pdf.urls()
    }
    before.update(owner_pdf.excluded())
    before.update(
        exchange_pdf.identity(url)[1]
        for url in owner_pdf.urls() + link_pdf.urls() + witness_pdf.urls()
    )
    record = load(scope_index.RECORD)
    require(
        len(sources) == len(numbers) == record["selected"] <= 420
        and sources == sorted(sources)
        and sha(canonical(sources)) == record["urls"]
        and record["previous"] == sha(balance_index.RECORD.read_bytes())
        and not numbers.intersection(before | anchor_index.EXCLUDE),
        "reused or missing document",
    )
    return sources


def reader():
    r = confirm_pdf.isolated_reader()
    r.HOME, r.CACHE, r.REFERENCE = HOME, CACHE, REFERENCE
    r.URLS, r.PINS, r.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    r.INDEX_SHA, r.LINK, r.urls = INDEX_SHA, exchange_pdf.LINK, urls
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    for k in ("first", "fetch", "reference", "check"):
        group.add_argument("--" + k, action="store_true")
    p.add_argument("--follow", action="store_true")
    args = p.parse_args()
    if args.first or args.fetch:
        reader().fetch(args.first)
    elif args.reference or args.check:
        reader().scan(args.reference, args.follow)
    else:
        print("registered", len(urls()))
