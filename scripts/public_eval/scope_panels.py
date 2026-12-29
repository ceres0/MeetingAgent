"""One pinned registry per study, sharing the existing slow public-page reader."""

import argparse
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import anchor_panels as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.scope_index import HOME

INDEX = PUBLIC / "scope-panels.json"
OUT = PUBLIC / "scope-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "a1060c8b9a08ef992b840559bd1993fbed710dd887eeceb3e9c0b2b1486d846f"


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    require(
        len(set(data)) == len(data) == 720
        and data == sorted(data)
        and not set(data).intersection(load(prior.PUBLIC / "anchor-panels.json"))
        and not set(data).intersection(load(PUBLIC / "balance-panels.json"))
        and all(prior.ALLOW.fullmatch(v) for v in data),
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
