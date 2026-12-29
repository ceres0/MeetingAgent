"""Acquire only the preselected notices, under the frozen two-reader import contract."""

import argparse
from functools import lru_cache

from scripts.public_eval import (
    anchor_index,
    clause_pdf,
    confirm_pdf,
    exchange_pdf,
    link_pdf,
    owner_pdf,
    witness_pdf,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

URLS = anchor_index.URLS
PINS = PUBLIC / "anchor-pdf-archive.json"
HOME = anchor_index.HOME
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "0fbcae0756eed01e2c07c954f43fa06068ca827a7a457eb0892cce68cdd2f686"


@lru_cache(maxsize=1)
def urls():
    require(sha(URLS.read_bytes()) == INDEX_SHA, "URL list changed")
    sources = load(URLS)
    numbers = {exchange_pdf.identity(url)[1] for url in sources}
    before = {exchange_pdf.identity(url)[1] for url in clause_pdf.urls()}
    before.update(owner_pdf.excluded())
    before.update(
        exchange_pdf.identity(url)[1]
        for url in owner_pdf.urls() + link_pdf.urls() + witness_pdf.urls()
    )
    record = load(anchor_index.RECORD)
    require(
        len(sources) == len(numbers) == record["selected"] <= 480
        and sources == sorted(sources)
        and sha(canonical(sources)) == record["urls"]
        and record["previous"] == sha(anchor_index.prior.SUPPLEMENT.read_bytes())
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
