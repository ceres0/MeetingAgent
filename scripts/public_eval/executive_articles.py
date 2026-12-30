"""One attributed event per page, separate from publisher summaries and promotions."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import trio_articles as settings
from scripts.public_eval import turns_articles as markup

COMMERCE = "www.ebrun.com"
MONEY = "finance.sina.com.cn"
TECH = "tech.sina.com.cn"
CONTAINERS = {
    TECH: settings.CONTAINERS[MONEY],
    MONEY: settings.CONTAINERS[MONEY],
    COMMERCE: ("div", "class", "post-text"),
}
STAMPS = {
    TECH: settings.BYLINE[MONEY],
    MONEY: settings.BYLINE[MONEY],
    COMMERCE: re.compile(r'<p class="date-time">\s*' + markup.DAY),
}


def parse(url, raw):
    host = urlsplit(url).hostname
    text = markup.base.decode(raw)
    with patch.dict(markup.SELECTORS, CONTAINERS), patch.dict(markup.DATES, STAMPS):
        date, parts = markup.extract(host, text)
    title = markup.previous.TITLE.search(text)
    if not date or not title or not parts or any(settings.LIMITED.search(x) for x in parts):
        return None
    expected = date.replace("-", "") if host == COMMERCE else date
    if "/" + expected + "/" not in url:
        return None
    return date, markup.base.scrub(title[1]), parts
