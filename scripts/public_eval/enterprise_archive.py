"""Fetch only preselected, public corporate disclosures. No sessions or script execution."""

import argparse
import json
import re
import time
from collections import Counter
from datetime import date
from html.parser import HTMLParser

import httpx

from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha
from scripts.public_eval.field_archive import client, fetch

WORK = ROOT / "data/local/enterprise-v1"
ORIGIN = "https://irm.cninfo.com.cn/interview/interview/activityInfo?activityId="
SOURCES = ("web", "pdf")
MANIFEST = PUBLIC / "enterprise-archive.json"
LONG_MANIFEST = PUBLIC / "enterprise-long-archive.json"
SAMPLES = {"1418709165036597248", "1437389171721510912"}


class Replies(HTMLParser):
    """Only text inside answer containers in the visible discussion, never account metadata."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fields = {}
        self.replies = []
        self.depth = 0
        self.thread = 0
        self.answer = 0
        self.skip = 0
        self.buffer = []
        self.time = ""

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag in {"script", "style", "template", "noscript"}:
            self.skip += 1
        if self.skip:
            return
        if tag == "input" and attr.get("id") in {
            "stockCodeInter",
            "stockTypeInterTitle",
            "companyName",
        }:
            self.fields[attr["id"]] = attr.get("value", "")
        if tag == "div":
            self.depth += 1
            if attr.get("id") == "interview-records":
                self.thread = self.depth
        if tag == "img" and self.thread and (attr.get("src") or "").endswith("/ans_icon.png"):
            self.answer = self.depth
            self.buffer = []

    def handle_data(self, s):
        if not self.skip and self.answer:
            self.buffer.append(s)
        if (
            not self.skip
            and not self.time
            and (
                day := re.fullmatch(r"\s*(20\d\d-\d\d-\d\d)\s+\d\d:\d\d\s*[-至]\s*\d\d:\d\d\s*", s)
            )
        ):
            self.time = day[1]

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template", "noscript"}:
            self.skip = max(0, self.skip - 1)
        elif tag == "div" and not self.skip and self.depth > 0:
            if self.depth == self.answer:
                text = " ".join("".join(self.buffer).split())
                if text and text not in self.replies:
                    self.replies.append(text)
                self.answer = 0
            if self.depth == self.thread:
                self.thread = 0
            self.depth -= 1


def web_content(raw):
    parser = Replies()
    parser.feed(raw.decode("utf-8-sig"))
    parser.close()
    fields = parser.fields
    company = fields.get("companyName", "")
    code = fields.get("stockCodeInter", "")
    title = fields.get("stockTypeInterTitle", "")
    if (
        not re.fullmatch(r"[03689]\d{5}", code)
        or not company
        or not re.search("业绩说明|业绩交流|投资者交流|投资者接待", title)
    ):
        raise ValueError("identity")
    if (
        not parser.time
        or not "2008-01-01" <= date.fromisoformat(parser.time).isoformat() <= "2026-12-27"
    ):
        raise ValueError("date")
    if not parser.replies:
        raise ValueError("no_answer")
    return {"issuer": code, "name": company, "date": parser.time, "replies": parser.replies}


def canonical(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def ordered(kind, prefix=""):
    if prefix not in ("", "long-"):
        raise ValueError("unknown batch")
    keys = load(PUBLIC / f"enterprise-{prefix}{kind}.json")
    pattern = (
        r"\d{15,22}"
        if kind == "web"
        else r"https://static\.cninfo\.com\.cn/finalpage/202[45]-\d\d-\d\d/\d{10}\.[pP][dD][fF]"
    )
    if prefix:
        if set(keys) & set(ordered(kind)):
            raise ValueError("overlap with first sample")
        if kind == "pdf":
            pattern = (
                r"https://static\.cninfo\.com\.cn/finalpage/2026-0[1-6]-\d\d/\d{10}\.[pP][dD][fF]"
            )
    if (
        not 1 <= len(keys) <= 420
        or set(keys) & SAMPLES
        or len(keys) != len(set(keys))
        or any(not re.fullmatch(pattern, key) for key in keys)
    ):
        raise ValueError("invalid source list")
    return keys


def read_page(c, ident, expected):
    dest = WORK / "pages" / (ident + ".html")
    if not dest.exists():
        time.sleep(2.4)
        with c.stream("GET", ORIGIN + ident) as r:
            r.raise_for_status()
            raw = bytearray()
            for chunk in r.iter_bytes(65536):
                raw.extend(chunk)
                if len(raw) > 4000000:
                    raise ValueError("large")
        if b"<html" not in raw[:4096].lower():
            raise ValueError("not_html")
        dest.write_bytes(raw)
    row = web_content(dest.read_bytes())
    digest = sha(canonical(row))
    if expected and expected != digest:
        raise ValueError("changed reply text")
    return digest


def acquire(kind, initial, *, prefix=""):
    manifest = LONG_MANIFEST if prefix else MANIFEST
    rec = WORK / f"{prefix}{kind}-files.json"
    if initial and manifest.exists():
        raise ValueError("already frozen")
    previous = load(manifest)[kind] if not initial else {}
    (WORK / "pages").mkdir(exist_ok=True, mode=0o700, parents=True)
    rows = load(rec) if rec.exists() and initial else {}
    with client() as c:
        for i, item in enumerate(ordered(kind, prefix), 1):
            if item in rows:
                continue
            stamp = previous.get(item)
            if stamp and len(stamp) != 64:
                rows[item] = stamp
                continue
            try:
                rows[item] = (
                    read_page(c, item, stamp) if kind == "web" else fetch(c, "ir", item, stamp)
                )
            except (httpx.HTTPError, ValueError, UnicodeError) as err:
                if not initial:
                    raise
                rows[item] = (
                    str(err)
                    if str(err) in {"identity", "date", "no_answer", "large", "not_html"}
                    else type(err).__name__
                )
            if initial:
                rec.write_bytes(canonical(rows))
            if i % 15 == 0:
                print(
                    kind, i, Counter("ok" if len(v) == 64 else v for v in rows.values()), flush=True
                )
    if not initial and rows != previous:
        raise ValueError("different records")
    rec.write_bytes(canonical(rows))
    print(kind, len(rows), sum(len(v) == 64 for v in rows.values()))


def freeze(prefix=""):
    manifest = LONG_MANIFEST if prefix else MANIFEST
    data = {k: load(WORK / f"{prefix}{k}-files.json") for k in SOURCES}
    if any(set(ordered(k, prefix)) != data[k].keys() for k in SOURCES):
        raise ValueError("incomplete downloads")
    if manifest.exists() and data != load(manifest):
        raise ValueError("preserve initial inputs")
    manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", choices=SOURCES)
    p.add_argument("--first", action="store_true")
    p.add_argument("--long", action="store_true")
    opt = p.parse_args()
    tag = "long-" if opt.long else ""
    if opt.fetch:
        acquire(opt.fetch, opt.first, prefix=tag)
    else:
        freeze(tag)
