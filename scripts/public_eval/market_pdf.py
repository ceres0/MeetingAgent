"""Shanghai disclosure archive. Strictly local file names, same rate and PDF limits."""

import argparse
import re
from datetime import date

from scripts.public_eval import confirm_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

LINK = re.compile(
    r"https://dataclouds\.cninfo\.com\.cn/shgonggao/(investor/)?(202[0-6])/(20\d{2}-?\d{2}-?\d{2})/([a-f0-9]{32})\.[pP][Dd][Ff]"
)
PILOT = "18ce61748368fba1029803313a9028c1ae401c7f563acc9990eca6a07aca47d1"
INDEX = "ab63c725e2c2421cc09d4cfbe8e229b91e2c59142ce48276b953009a81320ba9"
HOME = ROOT / "data/local/market-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
PINS = PUBLIC / "market-pdf-archive.json"
URLS = PUBLIC / "market-pdf.json"


def identity(url):
    m = LINK.fullmatch(url)
    if not m or not m[3].startswith(m[2]):
        raise ValueError("unexpected document")
    day = date.fromisoformat(m[3]).isoformat()
    if day > "2026-12-28" or (m[3] != (day.replace("-", "") if m[1] else day)):
        raise ValueError("unexpected calendar value")
    return day, m[4]


def urls(pilot=False):
    file = PUBLIC / "market-pilot.json" if pilot else URLS
    if sha(file.read_bytes()) != (PILOT if pilot else INDEX):
        raise ValueError("unrecognized index")
    values = load(file)
    ids = {identity(url)[1] for url in values}
    if (
        len(ids) != len(values)
        or len(ids) > 400
        or (not pilot and len(ids) != 310)
        or (pilot and len(ids) != 12)
    ):
        raise ValueError("unexpected digest list")
    return values


def reader(pilot=False):
    worker = confirm_pdf.isolated_reader()
    worker.CACHE, worker.REFERENCE, worker.HOME = CACHE, REFERENCE, HOME
    worker.PINS = CACHE / "pilot.json" if pilot else PINS
    worker.PROGRESS = CACHE / "receipts.json"
    worker.identity = identity
    worker.urls = lambda: urls(pilot)
    return worker


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pilot", action="store_true")
    g = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        g.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    args = p.parse_args()
    worker = reader(args.pilot)
    if args.first or args.fetch:
        if args.first and not args.pilot:
            old = reader(True).archive()
            receipts = load(worker.PROGRESS)
            if any(receipts.get(k) != h for k, h in old.items()):
                raise ValueError("changed pilot")
        worker.fetch(args.first)
    elif args.reference or args.check:
        worker.scan(args.reference, args.follow)
    else:
        print(len(worker.urls()))
