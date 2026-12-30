"""Company Q&A and industry conversations, sealed before reading any new body."""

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

HOME = scope_index.HOME.parent / "industry-v1"

INDEX = PUBLIC / "industry-panels.json"
OUT = PUBLIC / "industry-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "081a853124a53509d37ad6b9a5823314b53b6c5fac3b82fca20e592042ea93e8"
ALLOW = re.compile(
    r"https://(?:roadshow\.cnstock\.com/fbh/[a-z0-9]{4,27}"
    r"|finance\.sina\.com\.cn/[\w/-]+/\d{4}-\d\d-\d\d/doc-[a-z0-9]+\.shtml"
    r"|www\.(?:autohome\.com\.cn/news/\d{6}/\d+\.html"
    r"|eeo\.com\.cn/\d{4}/\d{4}/\d+\.shtml|brandstar\.com\.cn/in-depth/\d+))"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope", "round", "turns", "trio", "executive", "summit")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower()
        for u in re.findall(r"https://[^)>\s]+", (PUBLIC / "industry-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 200
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 122,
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
