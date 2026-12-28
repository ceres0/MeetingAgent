"""New qualitative enterprise disclosures, using the previously pinned dual parser."""

import argparse
import re
from functools import lru_cache

from scripts.public_eval import confirm_pdf, semantic_early
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "selective-pdf.json"
PINS = PUBLIC / "selective-pdf-archive.json"
HOME = ROOT / "data/local/selective-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "6bbb5f4bc5bd667cc9b7c6e70acaf69a6b022cb7e45c4700033b3e8e3d8a98d1"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(202[0-6]-\d\d-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)


@lru_cache(maxsize=1)
def prior_ids():
    return semantic_early.prior_ids() | frozenset(
        semantic_early.identity(u)[1] for u in semantic_early.urls()
    )


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("qualitative PDF list changed")
    records = load(URLS)
    ids = {identity(u)[1] for u in records}
    if len(records) != 307 or len(records) != len(ids) or ids & prior_ids():
        raise ValueError("duplicate, missing or previously used PDF")
    return records


def isolated_reader():
    # This instance is specific to the next issuer cohort.
    reader = confirm_pdf.isolated_reader()
    reader.HOME, reader.CACHE, reader.REFERENCE = HOME, CACHE, REFERENCE
    reader.URLS, reader.PINS, reader.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    reader.INDEX_SHA, reader.LINK, reader.urls = INDEX_SHA, LINK, urls
    return reader


_reader = isolated_reader()
identity = _reader.identity
local = _reader.local
read_pdf = _reader.read_pdf
archive = _reader.archive
header = _reader.header


def pdf_options(url, stamp):
    if url not in urls():
        raise ValueError("unregistered activity PDF")
    return _reader.pdf_options(url, stamp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        actions.add_argument("--" + name, action="store_true")
    parser.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    if args.first or args.fetch:
        _reader.fetch(args.first)
    elif args.reference or args.check:
        _reader.scan(args.reference, args.follow)
    else:
        print("frozen qualitative PDFs", len(urls()))
