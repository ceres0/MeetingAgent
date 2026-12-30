"""One pinned registry per study, sharing the existing slow public-page reader."""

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

HOME = scope_index.HOME.parent / "trio-v1"

INDEX = PUBLIC / "trio-panels.json"
OUT = PUBLIC / "trio-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "97d2d490106deb3705aacca1c3b53feea0573a22eb984b06987b4182b1c63b22"
ALLOW = re.compile(
    r"https://(?:www\.chinaventure\.com\.cn/news/[0-9]{1,4}-20(?:1[89]|2[0-6])[0-9]{4}-[0-9]{5,8}\.html"
    r"|finance\.sina\.com\.cn/(?:[a-zA-Z0-9_-]+/){0,5}20(?:1[89]|2[0-6])-[01]\d-[0-3]\d/(?:doc-)?[a-z0-9-]{6,35}\.shtml"
    r"|www\.huxiu\.com/article/[0-9]{5,9}\.html"
    r"|www\.thepaper\.cn/newsDetail_forward_[1-9][0-9]{5,8}"
    r"|auto\.gasgoo\.com/(?:news|News)/20(?:1[89]|2[0-6])/?[01]\d/[A-Za-z0-9]{8,32}\.shtml"
    r"|www\.infoq\.cn/article/[a-zA-Z0-9_-]{4,100}"
    r"|news\.pedaily\.cn/20(?:1[89]|2[0-6])[0-9]{2}/[0-9]{5,10}\.shtml)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope", "round", "turns")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower() for u in re.findall(r"https://[^)>\s]+", (PUBLIC / "trio-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 546
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 196,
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
