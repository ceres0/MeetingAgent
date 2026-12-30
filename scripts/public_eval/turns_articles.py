"""Identify dated article bodies, checking contiguous paragraphs in two ways.

No script execution or fetching from the parser. Hidden copies, headings, media and
unattributed text are boundaries rather than a way to join different speakers.
"""

import html
import re
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

from scripts.public_eval import anchor_speakers as base
from scripts.public_eval import round_speakers as previous

SELECTORS = previous.SELECTORS | {
    "www.geekpark.net": ("div", "id", "article-body"),
    "www.jiemian.com": ("div", "class", "article-content"),
    "www.infoq.cn": ("div", "class", "ProseMirror"),
    "www.leiphone.com": ("div", "class", "lph-article-comView"),
}
DAY = r"(201[89]|202[0-6])[-./]([01]\d)[-./]([0-3]\d)"
DATES = {
    k: re.compile(v.pattern.replace(previous.DAY, DAY), v.flags) for k, v in previous.DATES.items()
} | {
    "www.geekpark.net": re.compile(r'<span class="release-date"[^>]{0,100}>\s*' + DAY),
    "www.jiemian.com": re.compile(
        r'<p class="info-s"[^>]{0,40}>\s*(?:<span[^>]{0,60}>[^<]{0,40}</span>\s*){0,2}<span>\s*'
        + DAY
    ),
    "www.infoq.cn": re.compile(r'<ul class="read-time"[^>]{0,80}>\s*<li[^>]{0,80}>\s*' + DAY),
    "www.leiphone.com": re.compile(r'<td class="time"[^>]{0,70}>\s*' + DAY),
}
UNIX = re.compile(r'<span class="date" data-article-publish-time="([0-9]{10})"')
PARAGRAPH = re.compile(r"<(p|div)(?:\s[^>]{0,3000})?>(.*?)</\1\s*>", re.I | re.S)
BOLD = re.compile(r"<(?:b|strong)\b[^>]{0,300}>|(?:font-weight\s*:\s*(?:bold|[7-9]00))", re.I)
CENTER = re.compile(r'(?:text-align\s*:\s*center|align\s*=\s*["\']?center)', re.I)
HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
MUTE = {"script", "style", "iframe", "noscript", "template", "svg"}
GAP = {
    "img",
    "picture",
    "video",
    "audio",
    "figure",
    "figcaption",
    "hr",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "blockquote",
    "aside",
    "pre",
    "li",
    "button",
    "input",
    "canvas",
}


def published(host, headers):
    days = set()
    try:
        for header in headers:
            hits = DATES[host].findall(header)
            days.update(date(*(int(k) for k in v)) for v in hits)
            if host == "www.jiemian.com":
                days.update(
                    datetime.fromtimestamp(int(t), timezone(timedelta(hours=8))).date()
                    for t in UNIX.findall(header)
                )
    except (ValueError, OverflowError, OSError):
        return None
    if len(days) != 1:
        return None
    day = days.pop()
    return day.isoformat() if date(2018, 1, 1) <= day <= date(2026, 12, 28) else None


class Reader(HTMLParser):
    def __init__(self, host, source):
        super().__init__(convert_charrefs=True)
        self.tag, self.attr, self.value = SELECTORS[host]
        self.ace = host == "www.geekpark.net"
        self.source = source
        self.starts = [0] + [match.end() for match in re.finditer("\n", source)]
        self.heads = []
        self.blocks = []
        self.depth = 0
        self.muted = 0
        self.bad = False
        self.active = None
        self.buffer = []
        self.origin = 0
        self.parts = []

    def pos(self):
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def gap(self):
        parts = self.buffer if self.active else self.parts
        if (parts and parts[-1] != base.BREAK) or (self.active and not parts):
            parts.append(base.BREAK)

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if self.depth == 0:
            if tag != self.tag or (
                self.attr and self.value not in (props.get(self.attr) or "").split()
            ):
                return
            if (
                "hidden" in props
                or props.get("aria-hidden") == "true"
                or HIDDEN.search(props.get("style") or "")
            ):
                self.bad = True
            self.depth = 1
            self.heads.append(self.source[max(0, self.pos() - 18000) : self.pos()])
            self.parts = []
            self.blocks.append(self.parts)
            return
        if tag == self.tag:
            self.depth += 1
        if tag in MUTE:
            self.muted += 1
        if self.muted or tag in GAP:
            self.gap()
            return
        if tag == "p" or (
            self.ace and tag == "div" and "ace-line" in (props.get("class") or "").split()
        ):
            if (
                self.active
                and self.active[0] == "div"
                and tag == "p"
                and not base.scrub("".join(self.buffer))
            ):
                self.active = None
                self.gap()
            if self.active:
                self.bad = True
            self.active = (tag, self.depth)
            self.origin = self.pos()
            self.buffer = []
        if (
            "hidden" in props
            or props.get("aria-hidden") == "true"
            or HIDDEN.search(props.get("style") or "")
        ):
            self.gap()
            if self.active:
                self.buffer.append(base.BREAK)
            else:
                self.bad = True

    def handle_data(self, text):
        if not self.depth or self.muted:
            return
        if self.active:
            self.buffer.append(text)
        elif base.scrub(text):
            self.gap()

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag in MUTE:
            self.muted = max(0, self.muted - 1)
            return
        if self.active == (tag, self.depth):
            self.finish(tag)
        if tag == self.tag:
            self.depth -= 1
            if not self.depth and (self.active or self.muted):
                self.bad = True

    def finish(self, tag):
        self.active = None
        chunk = base.scrub("".join(self.buffer))
        if not chunk:
            return
        # A second extraction from the literal source range must agree in full.
        item = self.source[self.origin : self.pos()] + f"</{tag}>"
        other = PARAGRAPH.fullmatch(item)
        if not other or base.scrub(html.unescape(base.TAG.sub("", other[2]))) != chunk.replace(
            base.BREAK, ""
        ):
            self.gap()
            return
        if base.BREAK in chunk or CENTER.search(item):
            self.gap()
            return
        if not previous.HEAD.search(chunk) and (
            BOLD.search(item) or chunk.endswith(("？", "?")) or not previous.END.search(chunk)
        ):
            # Retain the surrounding introductions for name checks, but
            # make it impossible to include the caption as a continuation.
            self.gap()
            self.parts.append(chunk)
            self.gap()
        else:
            self.parts.append(chunk)


def extract(host, source):
    r = Reader(host, source)
    r.feed(source)
    r.close()
    if (
        r.depth
        or r.bad
        or not r.blocks
        or len(r.blocks) > (2 if host == "www.jiemian.com" else 1)
        or any(b != r.blocks[0] for b in r.blocks[1:])
    ):
        return None, []
    return published(host, r.heads), r.blocks[0]


def parse(url, raw):
    host = urlsplit(url).hostname
    source = base.decode(raw)
    day, parts = extract(host, source)
    if day:
        stamp = day.replace("-", "")
        if host == "auto.gasgoo.com" and "/" + stamp[:6] + "/" not in url:
            day = None
        if host == "m.21jingji.com" and "/" + stamp + "/" not in url:
            day = None
    title = previous.TITLE.search(source)
    event = bool(previous.EVENT.search((title[1] if title else "") + "".join(parts[:16])[:900]))
    return day, parts, event
