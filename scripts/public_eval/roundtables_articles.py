"""Identify static, dated corporate discussions and preserve hard paragraph boundaries."""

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
TAG = {
    TMT: ("article", None, None),
    NBD: ("div", "class", "g-articl-text"),
    AUTO: ("div", "id", "artibody"),
    DONEWS: ("div", "class", "general-article"),
}
DATES = {
    TMT: re.compile(r'<p class="time" data-v-[a-f0-9]{6,12}>\s*' + reader.DAY),
    NBD: re.compile(r'<span class="time">\s*' + reader.DAY),
    AUTO: re.compile(r'<span class="date">\s*' + reader.DAY),
    DONEWS: re.compile(r'<div class="general-info-left">[^<]{0,52}?' + reader.DAY),
}


def parse(url, raw):
    host = urlsplit(url).hostname
    if host in paired.PRESS | paired.EVENT | paired.LOCAL | paired.GENERAL:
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
    if paired.FORMAL.search(start) or not paired.summit.EVENT.search(start):
        return None
    return day, title, parts
