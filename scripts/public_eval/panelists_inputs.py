"""Screen returning participants independently of either release or generated responses."""

import argparse
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import briefings_inputs as engine
from scripts.public_eval import operators_inputs as previous
from scripts.public_eval import panelists_articles as articles
from scripts.public_eval import panelists_panels as pages
from scripts.public_eval import panelists_speakers as speakers
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = pages.HOME
DATA = HOME / "panelists.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "panelists-sample.json"
REVIEW = PUBLIC / "panelists-intake.json"
QUESTION_ROLE, QUESTION_EFFECT = previous.QUESTION_ROLE, previous.QUESTION_EFFECT
question = previous.question
LIMIT = 72
USE = {"panel": LIMIT}
basic = previous.basic
scope = previous.scope
attrs = previous.attrs
groups = previous.groups


def order(s):
    return sha(("panelists/20/" + s).encode())


protocol = previous.protocol
store = previous.store
validate = previous.validate


def history():
    from scripts.public_eval.operators_boundaries import rebuild

    initial = previous.history()
    seen, used, before, days, guests = initial
    sample = load(previous.SAMPLE)
    require(
        sha(previous.DATA.read_bytes()) == sample["material"]
        and sha(previous.LOCAL.read_bytes()) == sample["provenance"],
        "different earlier sample",
    )
    for row, info in zip(load(previous.DATA), load(previous.LOCAL), strict=True):
        day, _, parts = previous.body(info["id"])
        turns, _, names = rebuild(parts, info, row[3])
        require(
            day == info["day"] and sha(canonical(parts)) == info["body"] and turns == row[-1],
            "old source changed",
        )
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(v for _, v in turns))))
        guests.update(sha(n.encode()) for n in names)
        days.add((urlsplit(previous.pages.urls()[info["id"]]).hostname, day))
        before.add(info["body"])
    return initial


def body(i):
    raw = pages.read(i)
    return articles.parse(pages.urls()[i], raw) if raw else None


multi_party = previous.multi_party
representatives = previous.representatives
turn_positions = previous.turn_positions


def screen(encoders):
    # The paired-answer parser is disabled. Reuse the existing language,
    # proximity, vocabulary, contiguous-turn and tokenizer tests.
    past = history()
    with patch.multiple(
        store,
        speakers=speakers,
        signature=multi_party(store.signature),
        history=lambda: past,
        pages=pages,
        body=body,
        articles=articles,
        order=order,
    ):
        return store.screen(encoders)


def collect(encoders):
    # Freeze screening before binding the existing, stricter deduplication
    # procedure to this new archive. Never redirect its own history reader.
    evidence = screen(encoders)
    with patch.multiple(
        engine,
        screen=lambda _: evidence,
        REVIEW=REVIEW,
        pages=pages,
        order=order,
        LIMIT=LIMIT,
    ):
        raw, loss, audit = engine.collect(encoders)
    by_host = Counter()
    selection = []

    def priority(row):
        record, meta, _ = row
        return (
            meta["people"] + int("q" in meta["roles"]) < 3,
            meta["review"][3] < 2,
            not meta["review"][2],
            meta["earlier"],
            meta["dense"],
            -len(record[-1]),
            order("balanced/" + record[0]),
        )

    multipart = 0
    pairs = 0
    for row in sorted(raw, key=priority):
        kind = urlsplit(pages.urls()[row[1]["id"]]).hostname
        two = priority(row)[0]
        if (two and pairs >= multipart) or by_host[kind] >= 15:
            loss["cap"] += 1
            loss["kept"] -= 1
            continue
        pairs += int(two)
        multipart += int(not two)
        by_host[kind] += 1
        selection.append(row)
    return sorted(selection, key=lambda r: order("tie/" + r[0][0])), loss, audit


def build(folder, capture):
    items = collect(tuple(protocol.tokenizers(folder)))
    parent = SimpleNamespace(SAMPLE=previous.SAMPLE)
    with patch.multiple(
        engine,
        previous=parent,
        collect=lambda _: items,
        DATA=DATA,
        LOCAL=LOCAL,
        SAMPLE=SAMPLE,
        REVIEW=REVIEW,
        pages=pages,
    ):
        return engine.build(folder, capture)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    _, _, roster = build(a.assets, a.capture)
    if not a.capture:
        require(roster == load(SAMPLE), "source drift")
