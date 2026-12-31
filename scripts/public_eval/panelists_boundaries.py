"""Verify a source-only component split, independently of any generation strategy."""

import argparse
from collections import Counter
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import briefings_boundaries as prior
from scripts.public_eval import panelists_inputs as src
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "panelists-boundaries.json"


def rebuild(parts, info, span):
    with src.speakers.names():
        return prior.previous_rebuild(parts, info, span)


ACTIVITY = PUBLIC / "panelists-replies.json"


def returning(identities, staff, positions):
    """Tie the repeat to the audited representative, even when a moderator returns."""
    members = {index for index, _ in staff}
    require(
        isinstance(positions, list)
        and positions
        and all(
            type(n) is int and 1 <= n <= len(identities) and identities[n - 1] in members
            for n in positions
        )
        and sorted(set(positions)) == positions,
        "wrong business speaker",
    )
    counts = Counter(identities[n - 1] for n in positions)
    require(max(counts.values()) >= 2, "only the interviewer returned")


def replies():
    review = load(src.REVIEW)["people"]
    chosen = []
    for record, row in zip(load(src.LOCAL), load(src.DATA), strict=True):
        identities = src.turn_positions(row[-1])
        staff = review[str(record["id"])]
        eligible = {n for n, _ in staff}
        places = [
            j
            for j, (_, s) in enumerate(row[-1], 1)
            if identities[j - 1] in eligible and len(s) >= 6 and not s.endswith(("?", "？"))
        ]
        returning(identities, staff, places)
        chosen.append(places)
    return dict(receipts=sha(OUT.read_bytes()), positions=chosen)


def verify():
    urls = src.pages.urls()
    sample = load(src.SAMPLE)
    frequency = Counter(urlsplit(urls[k]).hostname for k, *_ in sample["metadata"])
    require(max(frequency.values()) <= 15 and sample["n"] <= 72, "publisher overflow")
    with patch.multiple(prior, src=src, OUT=OUT, rebuild=rebuild):
        overlaps = prior.verify()
    require(
        2 * sample["sources"]["panel"]["three_speakers"] >= sample["n"] > 0, "too many interviews"
    )
    evidence = load(ACTIVITY)
    records = load(OUT)["receipts"]
    review = load(src.REVIEW)["people"]
    require(
        evidence["receipts"] == sha(OUT.read_bytes())
        and len(evidence["positions"]) == len(records),
        "changed responses",
    )
    for row, positions in zip(records, evidence["positions"], strict=True):
        returning(row[-1], review[str(row[0])], positions)
    return overlaps


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        with patch.multiple(prior, src=src, OUT=OUT, rebuild=rebuild):
            save(OUT, prior.collect())
        save(ACTIVITY, replies())
    print(len(verify()), "overlapping names")
