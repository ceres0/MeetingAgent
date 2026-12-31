"""Dated corporate panels only. Parse visible text, never scripts or client state."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import operators_articles as past
from scripts.public_eval.panelists_panels import access_screen

reader = past.reader
JOINT = None
CLOUD = "developer.aliyun.com"
INDUSTRY = "news.d1cm.com"
STAFF = "www.gaiaworks.cn"
SUPPLY = "www.10000link.com"
CONTAINERS = {
    STAFF: ("div", "class", "page_post_content"),
    CLOUD: ("div", "class", "article-inner"),
    INDUSTRY: ("div", "class", "wzCon"),
    SUPPLY: ("div", "class", "article__content"),
}
DATES = {
    STAFF: re.compile(r'"datePublished"\s*:\s*"' + reader.DAY),
    CLOUD: re.compile(r'<meta name="date" content="' + reader.DAY),
    INDUSTRY: re.compile(r'<div class="jizhexx">\s*<span>\s*' + reader.DAY),
    SUPPLY: re.compile(r'<meta property="article:published_time" content="' + reader.DAY),
}
EVENT = re.compile(
    past.EVENT.pattern
    + "|主题交流|平行论坛|峰会对话|企业对话|合作伙伴对话|高峰对话|高层论坛|跨界对谈|圆桌派|巅峰对话|对话环节|现场速记"
)
REFUSE = re.compile(
    "开通会员|会员专享|仅展示部分|订阅后|登录阅读|登录查看|登录后可见|付费阅读|完整内容见|下转|查看下页|阅读全文请|购买阅读全文|以下为会议预告"
)

# Empty spacers are ubiquitous here. The only nonempty layout line removed
# is a literal field name immediately before a separately signed paragraph.
# Preserve modality, article sections, images and every spoken character.
P_TAG = r"<p\b[^>]{0,420}>"
EMPTY = re.compile(
    P_TAG + r"\s*(?:<span\b[^>]{0,160}>\s*)?(?:<br\s*/?>|&nbsp;)\s*(?:</span>)?\s*</p>", re.I
)
ROLE = re.compile(
    P_TAG
    + r"\s*<strong\b[^>]{0,150}>\s*<span\b[^>]{0,160}>\s*(?:提问|回答)\s*</span>\s*</strong>\s*</p>"
    + r"(?=(?:\s*</?section\b[^>]{0,680}>){0,22}\s*"
    + P_TAG
    + r"\s*<strong\b[^>]{0,150}>\s*<span\b[^>]{0,160}>\s*[一-鿿]{2,5}[：:])",
    re.I,
)


def clean_layout(t):
    def blank(m):
        return re.sub(r"[^\n]", " ", m[0])

    return ROLE.sub(blank, EMPTY.sub(blank, t))


def original(host, url, raw):
    html = reader.base.decode(past.layout(raw))
    if html and host == INDUSTRY:
        html = clean_layout(html)
    title = html and reader.previous.TITLE.search(html)
    if not title:
        return
    with patch.dict(reader.SELECTORS, CONTAINERS), patch.dict(reader.DATES, DATES):
        _, paragraphs = reader.extract(host, html)
        day = reader.published(host, [html])
    if not day or not paragraphs:
        return
    if host == STAFF and (
        "-" + day.replace("-", "") not in url or html.count('"datePublished"') != 1
    ):
        return
    if host == INDUSTRY and "/" + day.replace("-", "") not in url:
        return
    if host == SUPPLY and "/" + day.replace("-", "") not in url:
        return
    return day, reader.base.scrub(title[1]), paragraphs


def parse(url, raw):
    if access_screen(raw):
        return
    host = urlsplit(url).hostname
    if host in CONTAINERS:
        result = original(host, url, raw)
    else:
        with patch.object(past, "EVENT", EVENT):
            result = past.parse(url, raw)
    if not result:
        return
    day, title, parts = result
    check = past.previous.paired
    summary = title + "".join(parts[:40])[:1800]
    if not EVENT.search(summary) or check.FORMAL.search(summary):
        return
    if any(
        p.search(v)
        for v in parts
        for p in (
            past.BLOCK,
            REFUSE,
            check.trio_articles.LIMITED,
            check.summit.PAYWALL,
            check.TRANSLATED,
        )
    ):
        return
    return day, title, past.Body(parts, title)
