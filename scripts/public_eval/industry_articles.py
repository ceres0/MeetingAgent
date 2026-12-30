"""Only dated, public article containers with continuous signed turns qualify."""

import re
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import summit_articles as base
from scripts.public_eval import turns_articles as reader

JOINT = base.JOINT
SINA = "finance.sina.com.cn"
EEO = "www.eeo.com.cn"
AUTO = "www.autohome.com.cn"
BRAND = "www.brandstar.com.cn"
CONTAINER = re.compile(
    r'<div\s+class="(style_Article_Wrap_Box__[a-zA-Z\d_-]{3,14})(?:\s[^"]{1,160})?"'
)
TAGS = {
    EEO: ("div", "class", "xx_boxsing"),
    BRAND: ("div", "class", "bs-article-body"),
}
DATES = {
    EEO: re.compile(r"<h1\b[^>]{0,110}>[^<]{1,250}</h1>\s*<p>\s*" + reader.DAY),
    AUTO: re.compile(r'<span class="\s*tw-ml-\[4px\]">\s*' + reader.DAY),
    BRAND: re.compile(r'<time\b[^>]{0,45}datetime="' + reader.DAY),
}


def parse(url, raw):
    host = urlsplit(url).hostname
    if host not in DATES and host != SINA:
        raise ValueError("unknown publication")
    text = reader.base.decode(raw)
    title = reader.previous.TITLE.search(text)
    if not title:
        return None
    if host == SINA:
        day, blocks, _ = base.exclusions.parse(url, raw)
    else:
        tags = TAGS.copy()
        if host == AUTO:
            classes = CONTAINER.findall(text)
            if len(classes) != 1:
                return None
            tags[AUTO] = ("div", "class", classes[0])
        with patch.dict(reader.SELECTORS, tags), patch.dict(reader.DATES, DATES):
            day, blocks = reader.extract(host, text)
    if (
        not day
        or not blocks
        or any(base.PAYWALL.search(t) or base.exclusions.LIMITED.search(t) for t in blocks)
    ):
        return None
    if host == EEO and f"/{day[:4]}/{day[5:7]}{day[8:10]}/" not in url:
        return None
    if host == AUTO and f"/{day[:4]}{day[5:7]}/" not in url:
        return None
    if not base.EVENT.search(title[1] + "".join(blocks[:24])[:1200]):
        return None
    return day, title[1], blocks
