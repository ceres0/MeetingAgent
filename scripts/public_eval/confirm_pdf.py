"""Third public PDF pool. Use the same parser and acquisition limits in a separate namespace."""

import argparse
import re
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from scripts.public_eval.blind_sources import PUBLIC, ROOT, sha

URLS = PUBLIC / "confirm-pdf.json"
PINS = PUBLIC / "confirm-pdf-archive.json"
HOME = ROOT / "data/local/confirm-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "a8d9d5ef99c9be297316bb5583340609637c9d61a7b48d5ce4a2eb2e3609068f"
READER_SHA = "2d3bef58812cd3701880d9286bd83713849d14e403bd048a8dab2de4610723df"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/((?:2025-(?:0[6-9]|1[0-2])|2026-\d\d)-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)
HISTORY = (
    "blind-business-files",
    "enterprise-archive",
    "enterprise-long-archive",
    "ir",
    "pair-sources",
    "retest-archive",
    "route-pdf",
    "support-archive",
    "transfer-pdf",
)


def isolated_reader():
    # The earlier evaluation uses module-level paths. Load the one pinned
    # local implementation under a private name, without mutating any imports
    # shared with the other data pools or accepting a path from the caller.
    path = Path(__file__).with_name("transfer_pdf.py")
    if path.is_symlink() or sha(path.read_bytes()) != READER_SHA:
        raise ValueError("frozen intake implementation changed")
    spec = spec_from_file_location(__name__ + "._reader", path)
    if not spec or not spec.loader:
        raise ValueError("no local collector")
    reader = module_from_spec(spec)
    spec.loader.exec_module(reader)
    reader.HOME, reader.CACHE, reader.REFERENCE = HOME, CACHE, REFERENCE
    reader.URLS, reader.PINS, reader.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    reader.INDEX_SHA, reader.LINK = INDEX_SHA, LINK
    return reader


_reader = isolated_reader()
identity = _reader.identity
local = _reader.local
header = _reader.header
read_pdf = _reader.read_pdf


@lru_cache(maxsize=1)
def prior_ids():
    old = set()
    for name in HISTORY:
        text = (PUBLIC / (name + ".json")).read_bytes()
        old.update(s.decode() for s in re.findall(rb"(\d{10})\.[Pp][Dd][Ff]", text))
    return frozenset(old)


def urls():
    links = _reader.urls()
    if len(links) > 300 or any(identity(url)[1] in prior_ids() for url in links):
        raise ValueError("old or unexpected activity document")
    return links


def archive():
    urls()
    return _reader.archive()


def pdf_options(url, stamp):
    if url not in urls():
        raise ValueError("unregistered confirmation document")
    return _reader.pdf_options(url, stamp)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        g.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    opt = p.parse_args()
    links = urls()
    if opt.first or opt.fetch:
        _reader.fetch(opt.first)
    elif opt.reference or opt.check:
        _reader.scan(opt.reference, opt.follow)
    else:
        print("frozen confirmation PDFs", len(links))
