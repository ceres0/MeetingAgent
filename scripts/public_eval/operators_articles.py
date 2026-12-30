"""Verify dated text only, excluding summaries, offer pages and navigation."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import briefings_articles as previous
from scripts.public_eval import executive_articles

reader = previous.reader
JOINT = None
MOBILE = "m.ebrun.com"
FOOD = "www.foodaily.com"
QBIT = "www.qbitai.com"
PRODUCT = "www.woshipm.com"
REVIEW = "www.tuoluo.cn"
STATIC = {
    QBIT: ("div", "class", "article"),
    REVIEW: ("div", "id", "content_acritle"),
    PRODUCT: ("div", "class", "article--content"),
    FOOD: ("div", "id", "image-box"),
    MOBILE: ("div", "id", "content"),
}
DATE = re.compile(
    r'<div class="article-attr">\s*<span class="author">[^<]{0,96}</span>\s*<span>\s*' + reader.DAY
)
EVENT = re.compile(
    previous.EVENT.pattern
    + "|对撞|研讨会|群访|问答|高峰对谈|采访|激辩|互动交流|访谈|沙龙|对谈|活动现场|现场问答|聊天实录|对话录|记者问|对答|谈话|对话整理|会后交流|媒体采访|媒体专访"
)
BLOCK = re.compile(
    "完整内容请|会员可见|付费观看|查看全文请|已订阅可|购买专栏|加入会员|付费后|需付费"
)
FREE = re.compile(r"\bvar\s+price\s*=\s*'([0-9.]+)'")
DATES = {
    QBIT: re.compile(r'<span class="date">\s*' + reader.DAY),
    REVIEW: re.compile(r'<span class="time" data-v-[a-f0-9]{6,12}>\s*' + reader.DAY),
    PRODUCT: re.compile(r"<time>\s*" + reader.DAY + r"\s*</time>"),
    FOOD: re.compile(
        r'<div class="float-right">\s*<i class="el-icon-time[^"]{0,36}"></i>\s*' + reader.DAY
    ),
}


BLANK = re.compile(rb"<p>\s*(?:<br\s*/?>|<strong>\s*<br\s*/?>\s*</strong>|&nbsp;)\s*</p>", re.I)


def layout(raw):
    # No content is removed. Preserve images, captions, headings and
    # inline linebreaks as separators and never join two speakers.
    return BLANK.sub(lambda m: b" " * len(m[0]), raw)


def extract(url, source, host):
    if not source or not (title := reader.previous.TITLE.search(source)):
        return None
    with patch.dict(reader.SELECTORS, STATIC):
        if host == QBIT:
            header = source.split('<div class="article_info">')
            if len(header) != 2 or header[1].count('<div class="zhaiyao">') != 1:
                return None
            info = header[1].split('<div class="zhaiyao">', 1)[0]
            if len(info) > 4000 or len(DATES[host].findall(info)) != 1:
                return None
            source, count = re.subn(
                r'<div class="zhaiyao">(?:(?!<div).){0,2800}?</div>',
                "<hr>",
                source,
                count=1,
                flags=re.S,
            )
            if count != 1:
                return None
            with patch.dict(reader.DATES, DATES):
                _, parts = reader.extract(host, source)
                day = reader.published(host, [info])
            if not day or f"/{day[:4]}/{day[5:7]}/" not in url:
                return None
        elif host == MOBILE:
            # Date is located before the body in the visible byline.
            # A long separate AI summary can intervene in newer articles.
            if FREE.findall(source) != ["0.0"] or source.count('id="content" class="cmsDiv"') != 1:
                return None
            before = source.split('id="content" class="cmsDiv"', 1)[0]
            with patch.dict(reader.DATES, {MOBILE: DATE}):
                _, parts = reader.extract(host, source)
                day = reader.published(host, [before[-48000:]])
        else:
            with patch.dict(reader.DATES, DATES):
                day, parts = reader.extract(host, source)
    if not day or not parts:
        return None
    return day, reader.base.scrub(title[1]), parts


class Body(list):
    """Bind the headline to the article for identity checks only.

    The list consumed by the tokenizer and speaker splitter stays identical.
    """

    def __init__(self, paragraphs, title):
        super().__init__(paragraphs)
        self.headline = title


def parse(url, raw):
    host = urlsplit(url).hostname
    if host in (FOOD, PRODUCT, QBIT, REVIEW):
        raw = layout(raw)
    if host in STATIC:
        result = extract(url, reader.base.decode(raw), host)
    elif host == executive_articles.COMMERCE:
        result = executive_articles.parse(url, raw)
    else:
        with patch.object(previous, "EVENT", EVENT):
            result = previous.parse(url, raw)
    if result is None:
        return None
    day, title, parts = result
    check = previous.paired
    if any(
        check.trio_articles.LIMITED.search(t)
        or check.summit.PAYWALL.search(t)
        or check.TRANSLATED.search(t)
        or BLOCK.search(t)
        for t in parts
    ):
        return None
    beginning = title + "".join(parts[:36])[:1500]
    if not EVENT.search(beginning) or check.FORMAL.search(beginning):
        return None
    return day, title, Body(parts, title)
