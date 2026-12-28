"""Pin public investor meetings unseen in the enterprise, route and transfer archives."""

import argparse
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import route_web
from scripts.public_eval.enterprise_archive import PUBLIC, WORK, load

HOME = WORK.parent / "semantic-v1"
URLS = PUBLIC / "semantic-web.json"
PINS = PUBLIC / "semantic-web-archive.json"


@contextmanager
def web_sources():
    # Keep the original parser, page cache, rate limit and enterprise exclusions.
    old = route_web.LAYOUT | set(route_web.source_ids()) | set(load(PUBLIC / "transfer-web.json"))
    with patch.multiple(route_web, LAYOUT=old, HOME=HOME, URLS=URLS, PINS=PINS):
        yield


def source_ids():
    with web_sources():
        return route_web.source_ids()


def fetch(first=False):
    with web_sources():
        route_web.fetch(first)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", action="store_true")
    fetch(parser.parse_args().first)
