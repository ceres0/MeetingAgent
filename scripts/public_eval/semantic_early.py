"""Temporal transfer sample. Validate two frozen URLs per year, then resume without retries.

For each pass use --first, --reference (PDFium) and --check (project environment).
Append --pilot for the preflight pass. Its receipts and page caches are reused.
"""

import argparse
import re
from functools import lru_cache

from scripts.public_eval import confirm_pdf, semantic_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "semantic-early.json"
PINS = PUBLIC / "semantic-early-archive.json"
HOME = ROOT / "data/local/semantic-early"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
PILOT = CACHE / "pilot.json"
INDEX_SHA = "79792b128b9645cd84ab8cc54f89b142c5e5889c8486eeb4a707ed50646ac904"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(201[5-9]-\d\d-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)


@lru_cache(maxsize=1)
def prior_ids():
    return semantic_pdf.prior_ids() | frozenset(
        semantic_pdf.identity(u)[1] for u in semantic_pdf.urls()
    )


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("frozen temporal transfer list changed")
    records = load(URLS)
    ids = {identity(u)[1] for u in records}
    if not 180 <= len(records) <= 250 or len(records) != len(ids) or ids & prior_ids():
        raise ValueError("duplicate, missing or previously used PDF")
    return records


def pilot_urls():
    by_digest = sorted(urls(), key=lambda u: sha(("early-preflight/" + u).encode()))
    return [
        u
        for y in range(2015, 2020)
        for u in [v for v in by_digest if identity(v)[0].startswith(str(y))][:2]
    ]


def isolated_reader(pilot=False):
    reader = confirm_pdf.isolated_reader()
    reader.HOME, reader.CACHE, reader.REFERENCE = HOME, CACHE, REFERENCE
    reader.URLS, reader.PINS, reader.PROGRESS = (
        URLS,
        PILOT if pilot else PINS,
        CACHE / "retrieved.json",
    )
    reader.INDEX_SHA, reader.LINK, reader.urls = INDEX_SHA, LINK, pilot_urls if pilot else urls
    return reader


_reader = isolated_reader()
identity = _reader.identity
local = _reader.local
header = _reader.header
read_pdf = _reader.read_pdf
archive = _reader.archive


def pdf_options(url, stamp):
    if url not in urls():
        raise ValueError("unregistered temporal transfer PDF")
    return _reader.pdf_options(url, stamp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        actions.add_argument("--" + name, action="store_true")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    worker = isolated_reader(True) if args.pilot else _reader
    if args.first or args.fetch:
        if args.first and not args.pilot:
            preflight = isolated_reader(True).archive()
            spool = load(worker.PROGRESS)
            if any(spool.get(k) != v for k, v in preflight.items()):
                raise ValueError("preflight responses changed")
        worker.fetch(args.first)
    elif args.reference or args.check:
        worker.scan(args.reference, args.follow)
    else:
        print("frozen temporal transfer PDFs", len(worker.urls()))
