"""Pinned 2022–23 public issuer activity PDFs. The default operation is offline.

Freeze the search URLs before --first. Use --fetch only for a pinned replay,
--reference with PDFium, and --check with the ordinary project environment.
Only metadata and counts may be displayed by this tool.
"""

import argparse
import json
import re
import time
from collections import Counter
from datetime import date

import httpx

from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha
from scripts.public_eval.field_archive import client

URLS = PUBLIC / "route-pdf.json"
PINS = PUBLIC / "route-pdf-archive.json"
HOME = ROOT / "data/local/route-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
LIMIT = 8_000_000
INDEX_SHA = "5bbd12ae86cf7a07d772f83eca7f5ed5f24d7ecf84004b05c5f06b428d9dc23f"
LINK = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(202[23]-\d\d-\d\d)/(\d{10})\.[Pp][Dd][Ff]"
)
DIGEST = re.compile("[a-f0-9]{64}")


def identity(url):
    match = LINK.fullmatch(url)
    if not match:
        raise ValueError("unexpected public PDF URL")
    return date.fromisoformat(match[1]).isoformat(), match[2]


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("frozen URL list changed")
    links = load(URLS)
    ids = {identity(url)[1] for url in links}
    if not 1 <= len(links) <= 420 or len(links) != len(ids):
        raise ValueError("missing or duplicate activity files")
    return links


def checked(data, expected=None):
    if len(data) > LIMIT or not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
        raise ValueError("invalid PDF")
    digest = sha(data)
    if expected is not None and digest != expected:
        raise ValueError("public PDF changed")
    return digest


def local(url):
    return CACHE / (identity(url)[1] + ".pdf")


def read_pdf(url, digest):
    path = local(url)
    if path.is_symlink() or path.stat().st_size > LIMIT:
        raise ValueError("unsafe local PDF")
    data = path.read_bytes()
    checked(data, digest)
    return data


def fetch_one(c, url, expected):
    dest = local(url)
    if dest.exists():
        return sha(read_pdf(url, expected))
    time.sleep(2.2)
    c.cookies.clear()
    with c.stream("GET", url, auth=None, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(65536):
            if len(data) + len(chunk) > LIMIT:
                raise ValueError("oversized PDF")
            data.extend(chunk)
    digest = checked(data, expected)
    with dest.open("xb") as f:
        f.write(data)
    return digest


def archive():
    results = load(PINS)
    if set(results) != set(urls()):
        raise ValueError("incomplete or unregistered collection")
    return results


def fetch(first):
    if first and PINS.exists():
        raise ValueError("already archived")
    frozen = {} if first else archive()
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    entries = {}
    with client() as c:
        for i, url in enumerate(urls(), 1):
            stamp = frozen.get(url)
            if stamp and not DIGEST.fullmatch(stamp):
                entries[url] = stamp
                continue
            try:
                entries[url] = fetch_one(c, url, stamp)
            except (httpx.HTTPError, ValueError) as err:
                if not first or (isinstance(err, httpx.ConnectError) and not entries):
                    raise
                entries[url] = type(err).__name__
            if i % 20 == 0:
                print(
                    i,
                    Counter("ok" if DIGEST.fullmatch(s) else s for s in entries.values()),
                    flush=True,
                )
    if first:
        with PINS.open("x") as out:
            json.dump(entries, out, ensure_ascii=False, indent=2, sort_keys=True)
            out.write("\n")
    elif entries != frozen:
        raise ValueError("replay drift")
    print("archived", len(entries), sum(bool(DIGEST.fullmatch(v)) for v in entries.values()))


def references(files=None):
    from importlib.metadata import version

    import pypdfium2 as pdf

    if version("pypdfium2") != "5.15.2":
        raise ValueError("use pypdfium2==5.15.2")
    REFERENCE.mkdir(exist_ok=True, parents=True, mode=0o700)
    records = archive() if files is None else files
    if set(records) - set(urls()):
        raise ValueError("unregistered PDF")
    for i, (url, stamp) in enumerate(records.items(), 1):
        if not DIGEST.fullmatch(stamp):
            continue
        raw = read_pdf(url, stamp)
        target = REFERENCE / (stamp + ".json")
        if target.exists():
            continue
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
        with target.open("x") as out:
            json.dump(pages, out, ensure_ascii=False)
        if i % 50 == 0:
            print("PDFium", i, flush=True)


def project_pages(raw, stamp):
    # Keep extraction isolated using the same resource-bounded worker as Studio.
    from meeting_agent.studio.pdf_import import PdfError, convert_pdf

    dest = REFERENCE / (stamp + "-pypdf.json")
    if not dest.exists():
        try:
            pages = convert_pdf(raw)["pages"]
        except PdfError:
            return []
        with dest.open("x") as out:
            json.dump(pages, out, ensure_ascii=False)
    return load(dest)


ACTIVITY = re.compile(r"投资者(?:关系(?:管理)?活动记录|调研记录)表?")
CODE = re.compile(r"(?:证券|股票|公司)(?:代码|代号)[：:]?([03689]\d{5})(?!\d)")
TRANSPOSED = re.compile(
    r"(?:证券|股票)代码[：:][^\d。]{2,12}?(?:证券|股票)简称[：:]([03689]\d{5})(?!\d)"
)
DETAILS = re.compile(
    r"活动类别|活动类型|参与单位|参与人员|参会人员|接待对象|调研机构|活动时间|活动日期"
)
DATE = re.compile(
    r"(?:活动时间|调研时间|会议时间|接待时间|活动日期|会议日期|时间)[：:]?"
    r"[^0-9。]{0,12}?(20\d{2})(?:年|[./-])(\d\d?)(?:月|[./-])(\d\d?)(?!\d)"
)
# Only an explicitly marked reply can enter the sample. It must be one
# continuous sentence in both parsers on the same page.
RESPONSE = re.compile(
    r"(?:^|[。？！!?；;])(?:[（(]?\d{1,2}[）)]?[、.:：]?)?"
    r"(?:公司|本公司)?(?:答复|回答|回复|答|A)\d{0,2}[：:、]",
    re.I,
)
SENTENCE = re.compile(r"[^。！？!?]{34,145}。")


def header(first_page, published):
    from scripts.public_eval.blind_business import FIRM
    from scripts.public_eval.enterprise_inputs import scrub

    head = scrub(first_page)[:1450]
    title = DETAILS.split(head[:420], maxsplit=1)[0]
    code = CODE.search(title) or TRANSPOSED.search(title)
    if not code:
        return "identity"
    # Some forms repeat a running title before the issuer. Do not use a
    # participant's company if the header itself lacks an issuer.
    firms = [m for part in ACTIVITY.split(title)[:-1] for m in FIRM.finditer(part)]
    if not firms:
        return "identity"
    company = firms[-1]
    when = DATE.search(head)
    if not when:
        return "date"
    try:
        day = date(*map(int, when.groups())).isoformat()
    except ValueError:
        return "date"
    if not "2021-12-01" <= day <= published:
        return "date"
    return code[1], company[0][-12:], day


def pairs(reference, other):
    from scripts.public_eval.enterprise_inputs import FIRST, eligible, scrub

    found = []
    for n, (a, b) in enumerate(zip(reference, other, strict=False), 1):
        raw, original = scrub(a), scrub(b)
        for match in RESPONSE.finditer(raw):
            # A salutation may itself end with an exclamation mark. Only
            # skip known greetings; never jump over a question or other prose.
            response = FIRST.sub("", raw[match.end() : match.end() + 360])
            candidate = SENTENCE.match(response)
            if not candidate:
                continue
            text = candidate[0]
            if eligible(text) and text in original and [n, text] not in found:
                found.append([n, text])
    return found


def pdf_options(url, stamp):
    """Return ((code, company suffix, day), [[one-based page, answer], ...])."""
    if not DIGEST.fullmatch(stamp):
        raise ValueError("invalid document stamp")
    published, _ = identity(url)
    raw = read_pdf(url, stamp)
    source = load(REFERENCE / (stamp + ".json"))
    if not source:
        return "unreadable", []
    info = header(source[0], published)
    if isinstance(info, str):
        return info, []
    other = project_pages(raw, stamp)
    if not other:
        return "unreadable", []
    return info, pairs(source, other)


def check():
    counts = Counter()
    issuers = set()
    replies = 0
    for url, stamp in archive().items():
        if not DIGEST.fullmatch(stamp):
            counts["unavailable"] += 1
            continue
        info, choices = pdf_options(url, stamp)
        if isinstance(info, str):
            counts[info] += 1
        elif not choices:
            counts["no_reply"] += 1
        else:
            counts["matched"] += 1
            issuers.add(info[0])
            replies += len(choices)
    print("files", dict(counts), "distinct issuers", len(issuers), "candidate answers", replies)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--first", action="store_true")
    g.add_argument("--fetch", action="store_true")
    g.add_argument("--reference", action="store_true")
    g.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.first or args.fetch:
        fetch(args.first)
    elif args.reference:
        references()
    elif args.check:
        check()
    else:
        print("candidate files", len(urls()))
