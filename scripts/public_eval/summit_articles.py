"""Extract dated public article containers, never embedded recommendations or scripts."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import trio_articles as exclusions
from scripts.public_eval import turns_articles as reader

PRESS = ("news.ifeng.com", "finance.ifeng.com", "tech.ifeng.com")
JOINT = "roadshow.cnstock.com"
PW, FIN = "www.pingwest.com", "www.yicai.com"
CONTENT = re.compile(r'<div class="(index_text_[a-zA-Z0-9_-]{3,16})">')
TAGS = {PW: ("article", "class", "article-style"), FIN: ("div", "id", "multi-text")}
DATES = {
    PW: re.compile(
        r'<p class="publish-time">\s*发布于\s*(201[89]|202[0-6])年([01]?\d)月([0-3]?\d)日'
    ),
    FIN: re.compile(r'<em class="f-fl">\s*' + reader.DAY),
    **{h: re.compile(r'<time itemProp="datePublished" dateTime="' + reader.DAY) for h in PRESS},
}
PAYWALL = re.compile(
    r"付费后|付费用户|仅供会员|订阅后|登录后阅读|扫码阅读|登录并阅读|展开剩余|以下为付费|开通VIP|需登录|试读结束|购买本文",
    re.I,
)
EVENT = re.compile(
    r"圆桌|对话|对谈|论坛|实录|发布会|见面会|峰会|研讨|沙龙|座谈|大会|分享会|交流会|访谈|群访|采访|闭幕|专场|恳谈|活动现场"
)


def parse(url, raw):
    host = urlsplit(url).hostname
    require_supported = (
        host in PRESS or host in TAGS or host in ("www.jiemian.com", "www.leiphone.com")
    )
    if not require_supported:
        raise ValueError("unknown event source")
    text = reader.base.decode(raw)
    title = reader.previous.TITLE.search(text)
    if not title:
        return None
    tags = TAGS.copy()
    if host in PRESS:
        names = CONTENT.findall(text)
        if len(names) != 1 or not re.search(
            r'<section class="index_main_content_[\w-]+" aria-label="正文">(?:<div>){0,2}<div class="index_articleBox_[\w-]+"[^>]{0,120}><div class="'
            + re.escape(names[0])
            + '">',
            text,
        ):
            return None
        tags[host] = ("div", "class", names[0])
    with patch.dict(reader.SELECTORS, tags), patch.dict(reader.DATES, DATES):
        day, blocks = reader.extract(host, text)
    if (
        not day
        or not blocks
        or any(PAYWALL.search(p) or exclusions.LIMITED.search(p) for p in blocks)
    ):
        return None
    if not EVENT.search(title[1] + "".join(blocks[:24])[:1200]):
        return None
    return day, title[1], blocks
