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

HOME = scope_index.HOME.parent / "round-v1"

INDEX = PUBLIC / "round-panels.json"
OUT = PUBLIC / "round-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "fc1538c78b869763bb94ad0e874308a225379bfa2e6a3ba8523eb170f4989cc6"
ALLOW = re.compile(
    r"https://(?:news\.pedaily\.cn/202[0-6][0-9]{2}/[0-9]+\.shtml"
    r"|www\.tmtpost\.com/[0-9]+\.html"
    r"|m\.21jingji\.com/article/202[0-6][0-9]{4}/herald/[a-f0-9]+\.html"
    r"|auto\.gasgoo\.com/(?:News|news)/202[0-6][0-9]{2}/[a-zA-Z0-9]+\.shtml"
    r"|www\.cyzone\.cn/article/[0-9]+\.html)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower() for u in re.findall(r"https://[^)\s]+", (PUBLIC / "round-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 900
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 210,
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
