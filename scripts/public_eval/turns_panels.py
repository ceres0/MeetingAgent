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

HOME = scope_index.HOME.parent / "turns-v1"

INDEX = PUBLIC / "turns-panels.json"
OUT = PUBLIC / "turns-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "bf1125ce64e9174a4bbf7946f8f12f0f066d1c5cbd1fd879bc2ddeb8e2dcb47f"
ALLOW = re.compile(
    r"https://(?:www\.jiemian\.com/article/[0-9]{5,11}\.html"
    r"|www\.leiphone\.com/category/[a-zA-Z0-9_-]{1,48}/[a-zA-Z0-9_-]{6,28}\.html"
    r"|www\.infoq\.cn/article/[a-zA-Z0-9_-]{4,100}"
    r"|www\.geekpark\.net/news/[0-9]{5,9}"
    r"|www\.tmtpost\.com/[0-9]{5,9}\.html"
    r"|m\.21jingji\.com/article/20(?:1[89]|2[0-6])[0-9]{4}/herald/[a-f0-9]{32}\.html"
    r"|auto\.gasgoo\.com/(?:news|News)/20(?:1[89]|2[0-6])[0-9]{2}/[a-zA-Z0-9]{8,27}\.shtml"
    r"|www\.cyzone\.cn/article/[0-9]{4,8}\.html)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope", "round")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower() for u in re.findall(r"https://[^)\s]+", (PUBLIC / "turns-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 785
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 156,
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
