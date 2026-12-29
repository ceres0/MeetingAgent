"""Load just the frozen fifth cohort with the previous briefing parser."""

import argparse
from functools import lru_cache

from scripts.public_eval import confirm_pdf, exchange_pdf, link_pdf, owner_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "witness-pdf.json"
PINS = PUBLIC / "witness-pdf-archive.json"
HOME = ROOT / "data/local/witness-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "df3020685f5799576417a2042e6b960a0489c4692a6d74af65613fb34941285f"


@lru_cache(maxsize=1)
def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("changed fifth panel")
    old = owner_pdf.excluded() | {
        exchange_pdf.identity(u)[1] for u in owner_pdf.urls() + link_pdf.urls()
    }
    items = load(URLS)
    ids = [exchange_pdf.identity(u)[1] for u in items]
    if not 0 < len(set(ids)) == len(items) <= 240 or old.intersection(ids):
        raise ValueError("reused source")
    return items


def reader():
    r = confirm_pdf.isolated_reader()
    r.HOME, r.CACHE, r.REFERENCE = HOME, CACHE, REFERENCE
    r.URLS, r.PINS, r.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    r.INDEX_SHA, r.LINK, r.urls = INDEX_SHA, exchange_pdf.LINK, urls
    r.header = link_pdf.header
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
