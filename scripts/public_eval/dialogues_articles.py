"""Reuse the dated static containers, with no investor-room adapters."""

import re
from urllib.parse import urlsplit

from scripts.public_eval import (
    industry_articles as articles,
)
from scripts.public_eval import (
    summit_articles as summit,
)
from scripts.public_eval import (
    trio_articles,
    turns_articles,
)

JOINT = None
LOCAL = {"www.autohome.com.cn", "www.eeo.com.cn"}
PRESS = {"www.jiemian.com", "www.leiphone.com", "www.yicai.com", "www.pingwest.com"}
GENERAL = {"www.huxiu.com", "www.thepaper.cn", "www.chinaventure.com.cn"}
EVENT = {"www.geekpark.net", "news.pedaily.cn"}
TRANSLATED = re.compile(
    r"以下为.{0,20}(?:翻译|译文)|原文(?:链接)?[：:]|本文编译|译自|以下内容.{0,10}翻译|[译翻]者[：:]|译者按|本文译|本文翻译|整理编译|中文译本|机器翻译|编译自"
)
FORMAL = re.compile(
    r"投资者关系活动记录表|业绩说明会|业绩发布会实录|财报电话会议|业绩电话会|股东大会问答"
)


# Empty layout paragraphs are not utterances. A br inside a real
# paragraph, an image, caption or hidden text remains a hard boundary.
EMPTY = re.compile(rb'<p(?: data-check-id="[0-9]{1,12}")?>[ \t\r\n]*<br[ \t]*/?>[ \t\r\n]*</p>')


def layout(raw):
    def same_width(m):
        return b" " * len(m[0])

    return EMPTY.sub(same_width, raw)


def parse(url, raw):
    domain = urlsplit(url).hostname
    if domain == "www.huxiu.com":
        raw = layout(raw)
    if domain in LOCAL | PRESS:
        hit = (articles if domain in LOCAL else summit).parse(url, raw)
        if not hit:
            return None
        day, title, paragraphs = hit
    elif domain in GENERAL | EVENT:
        body = turns_articles.base.decode(raw)
        header = turns_articles.previous.TITLE.search(body)
        if not header:
            return None
        day, paragraphs, _ = (trio_articles if domain in GENERAL else turns_articles).parse(
            url, raw
        )
        title = header[1]
        if not day or not paragraphs:
            return None
    else:
        raise ValueError("unsupported article")
    if any(
        trio_articles.LIMITED.search(s) or summit.PAYWALL.search(s) or TRANSLATED.search(s)
        for s in paragraphs
    ):
        return None
    beginning = title + "".join(paragraphs[:36])[:1500]
    if FORMAL.search(beginning) or not summit.EVENT.search(beginning):
        return None
    return day, title, paragraphs
