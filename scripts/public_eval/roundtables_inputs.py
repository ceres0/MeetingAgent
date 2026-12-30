"""Screen returning participants independently of either release or generated responses."""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import dialogues_inputs as previous
from scripts.public_eval import roundtables_articles as articles
from scripts.public_eval import roundtables_panels as pages
from scripts.public_eval import roundtables_speakers as speakers
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = pages.HOME
DATA = HOME / "roundtables.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "roundtables-sample.json"
REVIEW = PUBLIC / "roundtables-intake.json"
QUESTION_ROLE, QUESTION_EFFECT = previous.QUESTION_ROLE, previous.QUESTION_EFFECT
question = previous.question
LIMIT = 80
USE = {"panel": LIMIT}
basic = previous.basic
scope = previous.scope
attrs = previous.attrs
groups = previous.groups


def order(s):
    return sha(("roundtables/17/" + s).encode())


protocol = previous.protocol
store = previous.store
validate = previous.validate


def history():
    from scripts.public_eval.dialogues_boundaries import rebuild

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


def multi_party(preference):
    def rank(group, entry, guests):
        _, _, roles, names, _ = entry
        # A two-party interview may still qualify if both are company representatives.
        # First try the windows offering three simultaneous speaking positions.
        fewer_than_three = len(names) + int("q" in roles) < 3
        return (fewer_than_three, *preference(group, entry, guests))

    return rank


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
    options, loss, audit, seen = screen(encoders)
    checks = load(REVIEW)
    require(
        checks["archive"] == sha(pages.OUT.read_bytes())
        and checks["proposal"] == sha(canonical([v[0] for v in options.values()]))
        and set(map(str, options)) == set(checks["reviews"]),
        "intake no longer applies",
    )
    counts = Counter()
    sessions = set()
    recent = {}
    selected = []

    def priority(i):
        row, meta, _, _ = options[i]
        reading = checks["reviews"][str(i)]
        connects = isinstance(reading, list) and bool(reading[2])
        return (
            not connects,
            not (isinstance(reading, list) and reading[3] > 1),
            meta["earlier"],
            meta["dense"],
            meta["people"] < 2,
            not row[4][1],
            -len(row[-1]),
            row[0],
        )

    for i in sorted(options, key=priority):
        row, meta, grams, actors = options[i]
        record = checks["reviews"][str(i)]
        if isinstance(record, str):
            require(
                record
                in (
                    "roster",
                    "speech",
                    "business",
                    "duplicate",
                    "old_event",
                    "obscured",
                    "too_few",
                    "nonconsecutive",
                    "translation",
                ),
                "bad exclusion",
            )
            loss["audit_" + record] += 1
            continue
        validate(meta, record)
        require(
            meta["people"] + int("q" in meta["roles"]) >= 3 or record[3] >= 2, "not multi-party"
        )
        companies, board, links, responding = record
        event = order("event/" + str(board))
        when = date.fromisoformat(meta["day"])
        if (
            seen.present(grams)
            or event in sessions
            or any(abs((when - v).days) < 10 for k in actors for v in recent.get(k, ()))
        ):
            loss["shared_event"] += 1
            continue
        kind = urlsplit(pages.urls()[i]).hostname
        if counts[kind] >= 18 or len(selected) >= LIMIT:
            loss["cap"] += 1
            continue
        selected.append(
            (
                row,
                meta | dict(review=record),
                actors | {order("organization/" + str(n)) for n in companies} | {event},
            )
        )
        for key in actors:
            recent.setdefault(key, []).append(when)
        seen.add(grams)
        counts[kind] += 1
        sessions.add(event)
        loss["kept"] += 1
    return sorted(selected, key=lambda r: order("tie/" + r[0][0])), loss, audit


def build(folder, capture):
    options = collect(tuple(protocol.tokenizers(folder)))
    parent = SimpleNamespace(prior=protocol, SAMPLE=previous.SAMPLE)
    with patch.multiple(
        store,
        previous=parent,
        collect=lambda _: options,
        DATA=DATA,
        LOCAL=LOCAL,
        SAMPLE=SAMPLE,
        REVIEW=REVIEW,
        pages=pages,
    ):
        return store.build(folder, capture)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    _, _, roster = build(a.assets, a.capture)
    if not a.capture:
        require(roster == load(SAMPLE), "source drift")
