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

HOME = scope_index.HOME.parent / "executive-v1"

INDEX = PUBLIC / "executive-panels.json"
OUT = PUBLIC / "executive-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "24d80fe2dd7dea5dfae3da273083050de232f11e097894749cffe51926442ac3"
ALLOW = re.compile(
    r"https://(?:(?:finance|tech)\.sina\.com\.cn/(?:[a-zA-Z0-9_-]+/){0,5}20(?:1[89]|2[0-6])-[01]\d-[0-3]\d/doc-[a-z0-9]{6,35}\.shtml"
    r"|www\.ebrun\.com/20(?:1[89]|2[0-6])[01]\d[0-3]\d/\d{5,7}\.shtml)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in ("anchor", "balance", "scope", "round", "turns", "trio")
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower()
        for u in re.findall(r"https://[^)>\s]+", (PUBLIC / "executive-plan.md").read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 143
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 70,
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
