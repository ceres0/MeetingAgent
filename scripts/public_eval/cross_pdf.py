"""Fresh enterprise records. Reuse the pinned, rate-limited PDF collector."""

import argparse
from functools import lru_cache

from scripts.public_eval import confirm_pdf, exchange_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "cross-pdf.json"
PINS = PUBLIC / "cross-pdf-archive.json"
HOME = ROOT / "data/local/cross-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "79333bed7abc8cbee3286a2fcf5792136d5c929d9f8e8438196e2b51005eb440"


@lru_cache(maxsize=1)
def excluded():
    return exchange_pdf.prior_ids() | frozenset(
        exchange_pdf.identity(u)[1] for u in exchange_pdf.urls()
    )


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("new roster")
    items = load(URLS)
    ids = {exchange_pdf.identity(u)[1] for u in items}
    if len(items) != len(ids) or len(ids) != 300 or ids & excluded():
        raise ValueError("duplicate, missing or known document")
    return items


def reader():
    mod = confirm_pdf.isolated_reader()
    mod.HOME, mod.CACHE, mod.REFERENCE = HOME, CACHE, REFERENCE
    mod.URLS, mod.PINS, mod.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    mod.INDEX_SHA, mod.LINK, mod.urls = INDEX_SHA, exchange_pdf.LINK, urls
    return mod


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        src.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    a = p.parse_args()
    if a.first or a.fetch:
        reader().fetch(a.first)
    elif a.reference or a.check:
        reader().scan(a.reference, a.follow)
    else:
        print("held-out disclosures", len(urls()))
