"""A second, issuer-independent PDF intake. Default operation is fully offline.

Freeze URLs before --first. Use --fetch for subsequent reproductions.
--reference runs with PDFium, --check runs in the project environment.
--follow lets these two stages process verified files while fetching continues.
"""

import argparse
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import httpx

from scripts.public_eval import route_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha
from scripts.public_eval.field_archive import client

URLS = PUBLIC / "transfer-pdf.json"
PINS = PUBLIC / "transfer-pdf-archive.json"
HOME = ROOT / "data/local/transfer-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
PROGRESS = CACHE / "retrieved.json"
INDEX_SHA = "3ba7ce6112ada6dc958270809ba25820b57143c51f536d545af0c8e3a46fe7e9"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(202[0145]-\d\d-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)
INTERVAL = 1.81


def identity(url):
    m = LINK.fullmatch(url)
    if not m:
        raise ValueError("unexpected public PDF URL")
    return date.fromisoformat(m[1]).isoformat(), m[2]


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("frozen PDF list changed")
    records = load(URLS)
    ids = {identity(u)[1] for u in records}
    if len(ids) != len(records) or not 240 <= len(ids) <= 330:
        raise ValueError("duplicate or missing document")
    return records


def local(url):
    return CACHE / (identity(url)[1] + ".pdf")


def read_pdf(url, digest):
    path = local(url)
    if path.is_symlink() or path.stat().st_size > route_pdf.LIMIT:
        raise ValueError("unsafe local PDF")
    raw = path.read_bytes()
    route_pdf.checked(raw, digest)
    return raw


class Throttle:
    """One clock shared across all workers, independent of response times."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last = None

    def __call__(self, request):
        identity(str(request.url))
        if request.method != "GET":
            raise ValueError("only public documents")
        request.headers.pop("cookie", None)
        request.headers.pop("authorization", None)
        with self.lock:
            if self.last is not None:
                due = self.last + INTERVAL
                while (remaining := due - time.monotonic()) > 0:
                    time.sleep(remaining)
            self.last = time.monotonic()


def one(c, url, expected):
    file = local(url)
    if file.exists():
        return sha(read_pdf(url, expected))
    with c.stream("GET", url, auth=None, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(65536):
            if len(data) + len(chunk) > route_pdf.LIMIT:
                raise ValueError("oversized PDF")
            data.extend(chunk)
    stamp = route_pdf.checked(data, expected)
    with file.open("xb") as f:
        f.write(data)
    return stamp


def save(path, entries):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(entries, sort_keys=True, indent=2) + "\n")
    part.replace(path)


def archive():
    records = load(PINS)
    if set(records) != set(urls()):
        raise ValueError("incomplete or unexpected transfer index")
    return records


def fetch(first):
    if first and PINS.exists():
        raise ValueError("preserve first response")
    links = urls()
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    frozen = {} if first else archive()
    entries = load(PROGRESS) if first and PROGRESS.exists() else {}
    if set(entries) - set(links):
        raise ValueError("stale receipts")
    with client() as c, ThreadPoolExecutor(max_workers=3) as pool:
        c.event_hooks = {"request": [Throttle()]}
        jobs = {}
        for url in links:
            if url in entries:
                continue
            stamp = frozen.get(url)
            if stamp and not route_pdf.DIGEST.fullmatch(stamp):
                entries[url] = stamp
                continue
            jobs[pool.submit(one, c, url, stamp)] = url
        for job in as_completed(jobs):
            url = jobs[job]
            try:
                entries[url] = job.result()
            except (httpx.HTTPError, ValueError) as exc:
                if not first:
                    raise
                entries[url] = type(exc).__name__
            if first:
                save(PROGRESS, entries)
            if len(entries) % 20 == 0:
                print(
                    len(entries),
                    Counter("ok" if len(v) == 64 else v for v in entries.values()),
                    flush=True,
                )
    if set(entries) != set(links) or (not first and entries != frozen):
        raise ValueError("response drift")
    if first:
        with PINS.open("x") as out:
            json.dump(entries, out, sort_keys=True, indent=2)
            out.write("\n")
    print("retrieved", len(entries), sum(len(v) == 64 for v in entries.values()))


def reference(raw, stamp):
    from importlib.metadata import version

    import pypdfium2 as pdf

    if version("pypdfium2") != "5.15.2":
        raise ValueError("pypdfium2==5.15.2 required")
    try:
        with pdf.PdfDocument(raw) as doc:
            pages = []
            for n in range(min(len(doc), 18)):
                page = doc[n]
                try:
                    text = page.get_textpage()
                    try:
                        pages.append(text.get_text_bounded(errors="replace"))
                    finally:
                        text.close()
                finally:
                    page.close()
    except pdf.PdfiumError:
        pages = []
    save(REFERENCE / (stamp + ".json"), pages)


def header(first_page, published):
    from scripts.public_eval.blind_business import FIRM
    from scripts.public_eval.enterprise_inputs import scrub

    head = scrub(first_page)[:1450]
    title = route_pdf.DETAILS.split(head[:420], maxsplit=1)[0]
    code = route_pdf.CODE.search(title) or route_pdf.TRANSPOSED.search(title)
    firms = [m for part in route_pdf.ACTIVITY.split(title)[:-1] for m in FIRM.finditer(part)]
    if not code or not firms:
        return "identity"
    when = route_pdf.DATE.search(head)
    if not when:
        return "date"
    try:
        day = date(*map(int, when.groups())).isoformat()
    except ValueError:
        return "date"
    # Allow December meetings filed in January, as in the preceding sample.
    if not f"{int(published[:4]) - 1}-12-01" <= day <= published:
        return "date"
    return code[1], firms[-1][0][-12:], day


def pdf_options(url, stamp):
    from meeting_agent.studio.pdf_import import PdfError, convert_pdf

    if not route_pdf.DIGEST.fullmatch(stamp):
        raise ValueError("invalid document stamp")
    day, _ = identity(url)
    raw = read_pdf(url, stamp)
    first = load(REFERENCE / (stamp + ".json"))
    if not first:
        return "unreadable", []
    info = header(first[0], day)
    if isinstance(info, str):
        return info, []
    cache = REFERENCE / (stamp + "-pypdf.json")
    if not cache.exists():
        try:
            pages = convert_pdf(raw)["pages"]
        except PdfError:
            pages = []
        save(cache, pages)
    other = load(cache)
    if not other:
        return "unreadable", []
    return info, route_pdf.pairs(first, other)


def scan(pdfium, follow):
    REFERENCE.mkdir(mode=0o700, parents=True, exist_ok=True)
    progress = set()
    links = set(urls())
    counts = Counter()
    firms = set()
    while True:
        closed = PINS.exists() and PINS.read_bytes().endswith(b"}\n")
        records = archive() if closed or not follow else load(PROGRESS) if PROGRESS.exists() else {}
        if set(records) - links:
            raise ValueError("unregistered document")
        for url, stamp in records.items():
            if url in progress:
                continue
            if not route_pdf.DIGEST.fullmatch(stamp):
                counts["unavailable"] += 1
            else:
                cached = REFERENCE / (stamp + ".json")
                if pdfium:
                    raw = read_pdf(url, stamp)
                    if not cached.exists():
                        reference(raw, stamp)
                    counts["checked"] += 1
                else:
                    if not cached.exists() and follow:
                        continue
                    info, choices = pdf_options(url, stamp)
                    if isinstance(info, str):
                        counts[info] += 1
                    elif not choices:
                        counts["no_reply"] += 1
                    else:
                        firms.add(info[0])
                        counts["matched"] += 1
                        counts["answers"] += len(choices)
            progress.add(url)
            if len(progress) % 50 == 0:
                print("verified", len(progress), flush=True)
        if closed and progress == links:
            break
        time.sleep(4)
    print("PDFium" if pdfium else "pypdf", dict(counts), "issuers", len(firms))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for name in ("first", "fetch", "reference", "check"):
        g.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    opt = p.parse_args()
    if opt.first or opt.fetch:
        fetch(opt.first)
    elif opt.reference or opt.check:
        scan(opt.reference, opt.follow)
    else:
        print("frozen PDFs", len(urls()))
