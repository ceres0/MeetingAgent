"""New qualitative enterprise disclosures, using the previously pinned dual parser."""

import argparse
import re
from functools import lru_cache

from scripts.public_eval import confirm_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "semantic-pdf.json"
PINS = PUBLIC / "semantic-pdf-archive.json"
HOME = ROOT / "data/local/semantic-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "423ea621b37a61f06232be29362d9084cc4998bfbc04b569eee8b5439fc0c2ee"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(202[0-6]-\d\d-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)


@lru_cache(maxsize=1)
def prior_ids():
    return confirm_pdf.prior_ids() | frozenset(
        confirm_pdf.identity(u)[1] for u in confirm_pdf.urls()
    )


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("qualitative PDF list changed")
    records = load(URLS)
    ids = {identity(u)[1] for u in records}
    if not 360 <= len(records) <= 460 or len(records) != len(ids) or ids & prior_ids():
        raise ValueError("duplicate, missing or previously used PDF")
    return records


def isolated_reader():
    # This instance is not shared with the confirmation or transfer pool.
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
