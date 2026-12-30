"""Use previously reviewed article layouts and dated publisher-specific HTML containers."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import (
    dialogues_articles as paired,
)
from scripts.public_eval import (
    executive_articles,
)
from scripts.public_eval import (
    turns_articles as reader,
)

JOINT = None
AUTO = "auto.sina.com.cn"
DONEWS = "www.donews.com"
NBD = "www.nbd.com.cn"
TMT = "www.tmtpost.com"
C114 = "www.c114.com.cn"
IT = "www.ithome.com"
DOIT = "www.doit.com.cn"
NUMERICAL = r"(201[89]|202[0-6])/([01]?\d)/([0-3]?\d)\s"
TAG = {
    C114: ("div", "class", "article_con"),
    IT: ("div", "id", "paragraph"),
    DOIT: ("div", "class", "entry-content"),
    TMT: ("article", None, None),
    NBD: ("div", "class", "g-articl-text"),
    AUTO: ("div", "id", "artibody"),
    DONEWS: ("div", "class", "general-article"),
}
DATES = {
    C114: re.compile(r'<div class="time">\s*' + NUMERICAL),
    IT: re.compile(r'<span id="pubtime_baidu">\s*' + NUMERICAL),
    DOIT: re.compile(r'<time class="entry-date published" datetime="' + reader.DAY),
    TMT: re.compile(r'<p class="time" data-v-[a-f0-9]{6,12}>\s*' + reader.DAY),
    NBD: re.compile(r'<span class="time">\s*' + reader.DAY),
    AUTO: re.compile(r'<span class="date">\s*' + reader.DAY),
    DONEWS: re.compile(r'<div class="general-info-left">[^<]{0,52}?' + reader.DAY),
}


PUBLISHED = re.compile(r'<span (?:class="date" )?data-article-publish-time="([0-9]{10})"')
HEADER = re.compile(
    r"<h1\b[^>]{0,110}>[^<]{1,250}</h1>\s*<p>\s*(?:[^<]{0,40}(?:<a [^>]{1,100}>[^<]{0,20}</a>)?\s*<span>)?"
    + reader.DAY
)


EVENT = re.compile(paired.summit.EVENT.pattern + "|专访|沟通会|媒体会|媒体答问|答记者问|专场问答")


def parse(url, raw):
    host = urlsplit(url).hostname
    if host in paired.PRESS | paired.EVENT | paired.LOCAL | paired.GENERAL:
        # Both JiEmian layouts must still agree on one article and a single
        # local date. EEO dates must also match the date in the canonical URL.
        with (
            patch.object(paired.summit, "EVENT", EVENT),
            patch.object(reader, "UNIX", PUBLISHED),
            patch.dict(paired.articles.DATES, {paired.articles.EEO: HEADER}),
        ):
            return paired.parse(url, raw)
    if host in (executive_articles.MONEY, executive_articles.TECH):
        result = executive_articles.parse(url, raw)
        if not result:
            return None
        day, title, parts = result
    elif host == "auto.gasgoo.com" or host in TAG:
        text = reader.base.decode(raw)
        if not text or not (m := reader.previous.TITLE.search(text)):
            return None
        title = reader.base.scrub(m[1])
        if host == C114:
            # A repeated opening tag in the publication notice creates an
            # empty paragraph in a browser. Preserve an explicit gap there.
            text = text.replace('<p class="Tp1"><p class="Tp1">', '<br><p class="Tp1">')
        if host in TAG:
            with patch.dict(reader.SELECTORS, TAG), patch.dict(reader.DATES, DATES):
                day, parts = reader.extract(host, text)
            if host in (AUTO, NBD) and f"/{day}/" not in url:
                return None
        else:
            day, parts, _ = reader.parse(url, raw)
    else:
        # No article in the delivered static HTML or no verified publisher layout.
        return None
    if (
        not day
        or not parts
        or any(
            paired.trio_articles.LIMITED.search(line)
            or paired.summit.PAYWALL.search(line)
            or paired.TRANSLATED.search(line)
            for line in parts
        )
    ):
        return None
    start = title + "".join(parts[:36])[:1500]
    if paired.FORMAL.search(start) or not EVENT.search(start):
        return None
    return day, title, parts
