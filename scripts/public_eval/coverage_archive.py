"""Recover only the registered public pages. No raw article belongs in Git."""

import argparse
import json
from collections import Counter
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import anchor_panels as reader
from scripts.public_eval import coverage_sources as source
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_panels import limited
from scripts.public_eval.semantic_runner import save


def reproduce(fetch=False):
    spec = source.check()
    urls = load(source.REGISTER)
    cache = source.HOME / "pages"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    sites = {}
    stopped = set()
    rows = []
    with reader.client() as browser, patch.object(reader, "PROGRESS", cache):
        retrieve = limited(reader.retrieve, cache)
        for entry in spec["entries"]:
            url, digest = urls[entry["page"]]
            host = urlsplit(url).hostname
            path = cache / (digest + ".html")
            if fetch and not path.exists():
                require(host not in stopped, "origin declined")
                if host not in sites:
                    sites[host] = reader.robots(browser, host)
                value, stop = retrieve(browser, url, sites[host])
                if stop:
                    stopped.add(host)
                require(value == digest, "page unavailable or changed")
            lines = source.paragraphs(digest)
            require(sha(canonical(lines)) == entry["page_text"], "different document")
            names, turns = source.extract(lines, entry["bounds"])
            require(len(names) == len(set(entry["seats"])), "speaker drift")
            rows.append(source.make_row(url, turns, entry["kind"]))
    require(
        sha((json.dumps(rows, sort_keys=True, indent=2) + "\n").encode()) == spec["material"],
        "different batch",
    )
    save(source.DATA, rows)
    return source.check(True)


def verify_history():
    """Require every 16-character run from old dialogue excerpts to be disjoint."""
    import re

    def runs(turns):
        text = re.sub("[^a-zA-Z0-9一-鿿]", "", "".join(t[1] for t in turns).lower())
        return {text[i : i + 16] for i in range(len(text) - 15)}

    current = set()
    for row in load(source.DATA):
        grams = runs(row[-1])
        require(grams and not current & grams, "possible repeated text in new cohort")
        current.update(grams)
    paths = [source.HOME.parent / "exchange-v1" / f for f in ("dev.json", "test.json")]
    for stage in (
        "cross",
        "owner",
        "link",
        "witness",
        "clause",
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
        "briefings",
        "operators",
        "panelists",
    ):
        paths.append(source.HOME.parent / (stage + "-v1") / (stage + ".json"))
    checked = 0
    for path in paths:
        for row in load(path):
            require(not current & runs(row[-1]), "possible repeated previous passage")
            checked += 1
    return checked


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", help="Only for missing selected pages")
    p.add_argument("--history", action="store_true", help="Requires all local historical excerpts")
    args = p.parse_args()
    spec = reproduce(args.fetch)
    print("speakers", dict(Counter(len(set(v["seats"])) for v in spec["entries"])))
    if args.history:
        print(verify_history(), "older excerpts checked")
