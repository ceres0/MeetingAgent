"""Business conversations with returning speakers, sealed before reading any new body."""

import argparse
import re
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import anchor_panels as prior
from scripts.public_eval import scope_index
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = scope_index.HOME.parent / "dialogues-v1"

INDEX = PUBLIC / "dialogues-panels.json"
OUT = PUBLIC / "dialogues-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "e484cd944b76dd295ce11ace5bd70998db4f92f788793e5159596a08c27e6561"
ALLOW = re.compile(
    r"https://(?:www\.(?:autohome\.com\.cn/news/20[12]\d{3}/\d+\.html"
    r"|chinaventure\.com\.cn/news/\d+-20[12]\d{5}-\d+\.html"
    r"|thepaper\.cn/newsDetail_forward_\d+|huxiu\.com/article/\d+\.html"
    r"|yicai\.com/news/\d+\.html|pingwest\.com/a/\d+"
    r"|leiphone\.com/category/[A-Za-z0-9_-]+/[a-zA-Z0-9_-]+\.html"
    r"|geekpark\.net/news/\d+|eeo\.com\.cn/20[12]\d/\d{4}/\d+\.shtml"
    r"|jiemian\.com/article/\d+\.html)|news\.pedaily\.cn/20[12]\d{3,5}/\d+\.shtml)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in (
            "anchor",
            "balance",
            "scope",
            "round",
            "turns",
            "trio",
            "executive",
            "summit",
            "industry",
        )
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower()
        for name in ("summit", "industry", "dialogues")
        for u in re.findall(r"https://[^)>\s]+", (PUBLIC / (name + "-plan.md")).read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 246
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 41,
        "unlisted page",
    )
    return data


@contextmanager
def reader():
    """Process-local, single threaded CLI. Do not modify the original study archive."""
    with patch.multiple(prior, INDEX=INDEX, OUT=OUT, PROGRESS=PROGRESS, PIN=PIN, urls=urls):
        yield prior


def archive():
    with reader() as r:
        return r.archive()


def read(index):
    with reader() as r:
        return r.read(index)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--fetch", action="store_true")
    g.add_argument("--register", action="store_true")
    a = p.parse_args()
    if a.register or a.fetch:
        with reader() as r:
            r.fetch(a.register)
    print(len(archive()), "page receipts")
