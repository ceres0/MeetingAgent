"""Management interviews and product briefings, registered before page collection."""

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

HOME = scope_index.HOME.parent / "briefings-v1"

INDEX = PUBLIC / "briefings-panels.json"
OUT = PUBLIC / "briefings-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "02b91af3f704b04ba7eef4a1333973801dcbe175768d5d4eca12fc1ca83b27b9"
ALLOW = re.compile(
    r"https://(?:www\.(?:autohome\.com\.cn/news/20[12]\d{3}/\d+\.html|chinaventure\.com\.cn/news/\d+-20[12]\d{5}-\d+\.html|thepaper\.cn/newsDetail_forward_\d+|huxiu\.com/article/\d+\.html|yicai\.com/news/\d+\.html|pingwest\.com/a/\d+|leiphone\.com/category/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\.html|eeo\.com\.cn/20[12]\d/\d{4}/\d+\.shtml|jiemian\.com/article/\d+\.html|nbd\.com\.cn/articles/20[12]\d-\d\d-\d\d/\d+\.html|tmtpost\.com/\d+\.html|donews\.com/news/detail/\d+/\d+\.html|ithome\.com/0/\d+/\d+\.htm|c114\.com\.cn/[a-z\d]+/\d+/[a-zA-Z0-9_-]+\.html|doit\.com\.cn/p/\d+\.html)|news\.pedaily\.cn/20[12]\d{3,5}/\d+\.shtml|(?:finance|tech|auto)\.sina\.com\.cn/[a-zA-Z0-9_/-]+/20[12]\d-\d\d-\d\d/(?:doc|detail)-[a-z0-9]+\.shtml|auto\.gasgoo\.com/[nN]ews/20[12]\d{3}/[a-zA-Z\d]+\.shtml)"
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
            "dialogues",
            "roundtables",
        )
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower()
        for name in ("summit", "industry", "dialogues", "roundtables", "briefings")
        for u in re.findall(r"https://[^)>\s]+", (PUBLIC / (name + "-plan.md")).read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 456
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 45,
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
