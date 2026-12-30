"""Dated joint meetings and business roundtables, sealed before reading any new body."""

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

HOME = scope_index.HOME.parent / "summit-v1"

INDEX = PUBLIC / "summit-panels.json"
OUT = PUBLIC / "summit-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "c3c92c3459f38bf896e45d7c8c1a0e9a70e71884d9045f276cfadf28b731f2f9"
ALLOW = re.compile(
    r"https://(?:roadshow\.cnstock\.com/fbh/[a-z0-9]{5,27}"
    r"|(?:news|tech|finance)\.ifeng\.com/c/[a-zA-Z0-9]{10,14}"
    r"|www\.(?:leiphone\.com/category/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\.html"
    r"|yicai\.com/news/\d+\.html|jiemian\.com/article/\d+\.html|pingwest\.com/a/\d+))"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope", "round", "turns", "trio", "executive")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower() for u in re.findall(r"https://[^)>\s]+", (PUBLIC / "summit-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 156
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 40,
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
