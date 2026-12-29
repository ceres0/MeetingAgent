"""Verify the date and issuer of completed, publicly filed earnings briefings."""

import argparse
import re
from datetime import date
from functools import lru_cache

from scripts.public_eval import confirm_pdf, exchange_pdf, owner_pdf, route_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "link-pdf.json"
PINS = PUBLIC / "link-pdf-archive.json"
HOME = ROOT / "data/local/link-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "656259655d97b2f84c9f8e4dd083d9f646b8218aa1195eb68426dd835f6cba86"
HELD = re.compile("召开了?|举行了?|举办了?|参加了?|组织了?|进行[了的]")
WHEN = re.compile(r"(?<!\d)(20\d\d)年(\d\d?)月(\d\d?)日")
SUBJECT = re.compile("业绩说明会|业绩发布会|业绩暨.*?说明会")


def require(value, message):
    if not value:
        raise ValueError(message)


def header(first_page, published):
    from scripts.public_eval.blind_business import FIRM
    from scripts.public_eval.enterprise_inputs import scrub

    page = scrub(first_page)[:1800]
    title = page[:480]
    issuer = route_pdf.CODE.search(title) or route_pdf.TRANSPOSED.search(title)
    event = SUBJECT.search(title)
    if not issuer or not event:
        return "identity"
    firms = list(FIRM.finditer(title[: event.start()]))
    if not firms:
        return "identity"
    for m in WHEN.finditer(page):
        try:
            when = date(*map(int, m.groups())).isoformat()
        except ValueError:
            continue
        # A notice of an upcoming call is not evidence that it took place.
        before = page[max(0, m.start() - 26) : m.start()]
        joined = page[max(0, m.start() - 26) : m.start() + 170]
        after = page[m.end() : m.end() + 162].split("。", 1)[0]
        if (
            published < when
            or (date.fromisoformat(published) - date.fromisoformat(when)).days > 60
            or re.search("预告|拟于|将于|预约", before + after[:16])
            or not HELD.search(before + after)
            or not SUBJECT.search(joined)
        ):
            continue
        return issuer[1], firms[-1][0][-12:], when
    return "date"


@lru_cache(maxsize=1)
def urls():
    require(sha(URLS.read_bytes()) == INDEX_SHA, "changed disclosure listing")
    items = load(URLS)
    ids = {exchange_pdf.identity(u)[1] for u in items}
    previous = owner_pdf.excluded() | {exchange_pdf.identity(v)[1] for v in owner_pdf.urls()}
    require(0 < len(items) == len(ids) <= 300 and not ids & previous, "known or repeated issue")
    return items


def reader():
    mod = confirm_pdf.isolated_reader()
    mod.HOME, mod.CACHE, mod.REFERENCE = HOME, CACHE, REFERENCE
    mod.URLS, mod.PINS, mod.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    mod.INDEX_SHA, mod.LINK, mod.urls = INDEX_SHA, exchange_pdf.LINK, urls
    mod.header = header
    return mod


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        mode.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    a = p.parse_args()
    if a.first or a.fetch:
        reader().fetch(a.first)
    elif a.reference or a.check:
        reader().scan(a.reference, a.follow)
    else:
        print("briefings", len(urls()))
