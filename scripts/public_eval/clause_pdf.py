"""Independent public issuer intake. Never follow links inside PDF text."""

import argparse
from functools import lru_cache

from scripts.public_eval import confirm_pdf, exchange_pdf, link_pdf, owner_pdf, witness_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "clause-sources.json"
PINS = PUBLIC / "clause-pdf-archive.json"
HOME = ROOT / "data/local/clause-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "e3cb770ca225dd7586d7f5f18ce465362aeec6eb35e9c6f56a991958c338c657"


@lru_cache(maxsize=1)
def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("changed source register")
    old = owner_pdf.excluded() | {
        exchange_pdf.identity(u)[1] for u in owner_pdf.urls() + link_pdf.urls() + witness_pdf.urls()
    }
    items = load(URLS)
    ids = [exchange_pdf.identity(u)[1] for u in items]
    if not len(set(ids)) == len(items) == 300 or old.intersection(ids):
        raise ValueError("reused source")
    return items


def reader():
    r = confirm_pdf.isolated_reader()
    r.HOME, r.CACHE, r.REFERENCE = HOME, CACHE, REFERENCE
    r.URLS, r.PINS, r.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    r.INDEX_SHA, r.LINK, r.urls = INDEX_SHA, exchange_pdf.LINK, urls
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    choices = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        choices.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    a = p.parse_args()
    if a.first or a.fetch:
        reader().fetch(a.first)
    elif a.reference or a.check:
        reader().scan(a.reference, a.follow)
    else:
        print(len(urls()), "additional company records")
