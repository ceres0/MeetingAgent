"""Parse only a signed, dated article container with a second check on every block."""

import re
from datetime import date
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import turns_articles as prior

CONTAINERS = {
    "www.chinaventure.com.cn": ("div", "class", "article_slice_pc"),
    "www.huxiu.com": ("div", "class", "article__content"),
    "finance.sina.com.cn": ("div", "id", "artibody"),
}
BYLINE = {
    "www.chinaventure.com.cn": re.compile(r'<div class="releaseTime">\s*<span>\s*' + prior.DAY),
    "www.huxiu.com": re.compile(r'<span class="article__time"[^>]{0,100}>\s*' + prior.DAY),
    "finance.sina.com.cn": re.compile(
        r'<span class="date">\s*(201[89]|202[0-6])年([01]\d)月([0-3]\d)日'
    ),
}
REPRINT = "www.thepaper.cn"
PUBLISHED = re.compile(r'<meta name="publishTime" content="' + prior.DAY)
CONTENT = re.compile(r'<div\b[^>]{0,160}class="(cententWrap__[a-zA-Z0-9_-]{3,18})"')
LIMITED = re.compile(
    "购买后阅读|查看付费内容|付费后阅读|登录后查看全文|开通会员查看|仅会员可读|会员专享内容|登录查看全部内容|开通会员阅读全文|付费解锁|订阅解锁"
)


def day_from_meta(src):
    dates = PUBLISHED.findall(src[:16000])
    if len(dates) != 1:
        return None
    try:
        day = date(*(int(d) for d in dates[0]))
    except ValueError:
        return None
    return day.isoformat() if date(2018, 1, 1) <= day <= date(2026, 12, 28) else None


def locate(host, src):
    if host == REPRINT:
        matches = CONTENT.findall(src)
        if len(matches) != 1:
            return None, []
        with patch.dict(prior.SELECTORS, {host: ("div", "class", matches[0])}):
            reader = prior.Reader(host, src)
            reader.feed(src)
            reader.close()
        if reader.bad or len(reader.blocks) != 1 or reader.depth:
            return None, []
        return day_from_meta(src), reader.blocks[0]
    with patch.dict(prior.SELECTORS, CONTAINERS), patch.dict(prior.DATES, BYLINE):
        return prior.extract(host, src)


def offset(url, day):
    if urlsplit(url).hostname != "www.chinaventure.com.cn":
        return 0
    try:
        key = url.split("-")[-2]
        dated = date(int(key[:4]), int(key[4:6]), int(key[6:]))
    except (ValueError, IndexError):
        return -1
    return (date.fromisoformat(day) - dated).days


def parse(url, raw):
    host = urlsplit(url).hostname
    source = prior.base.decode(raw)
    day, blocks = locate(host, source)
    if day:
        compact = day.replace("-", "")
        date_matches = {
            "finance.sina.com.cn": f"/{day}/" in url,
            "auto.gasgoo.com": f"/{compact[:6]}/" in url or f"/{day[:4]}/{day[5:7]}/" in url,
            "news.pedaily.cn": f"/{compact[:6]}/" in url,
            "www.chinaventure.com.cn": offset(url, day) in (0, 1, 2),
        }
        if not date_matches.get(host, True):
            day = None
    if any(LIMITED.search(p) for p in blocks):
        return day, [], False
    title = prior.previous.TITLE.search(source)
    event = bool(
        prior.previous.EVENT.search((title[1] if title else "") + "".join(blocks[:16])[:900])
    )
    return day, blocks, event
