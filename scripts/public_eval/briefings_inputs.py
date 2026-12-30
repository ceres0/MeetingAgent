"""Screen returning participants independently of either release or generated responses."""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import briefings_articles as articles
from scripts.public_eval import briefings_panels as pages
from scripts.public_eval import briefings_speakers as speakers
from scripts.public_eval import roundtables_inputs as previous
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = pages.HOME
DATA = HOME / "briefings.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "briefings-sample.json"
REVIEW = PUBLIC / "briefings-intake.json"
QUESTION_ROLE, QUESTION_EFFECT = previous.QUESTION_ROLE, previous.QUESTION_EFFECT
question = previous.question
LIMIT = 80
USE = {"panel": LIMIT}
basic = previous.basic
scope = previous.scope
attrs = previous.attrs
groups = previous.groups


def order(s):
    return sha(("briefings/18/" + s).encode())


protocol = previous.protocol
store = previous.store
validate = previous.validate


def history():
    from scripts.public_eval.roundtables_boundaries import rebuild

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
        # A two-party interview may still qualify with at least six turns.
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


def representatives(roles, sequence, record, people):
    """Require a returning named representative. A reporter never qualifies."""
    require(
        isinstance(sequence, list)
        and len(sequence) == len(roles)
        and all(
            type(k) is int and 0 <= k <= i and bool(k) == (v == "d")
            for i, (k, v) in enumerate(zip(sequence, roles, strict=True), 1)
        )
        and all(sequence[k - 1] == k for k in sequence if k)
        and isinstance(people, list)
        and all(
            isinstance(x, list) and len(x) == 2 and all(type(v) is int and v > 0 for v in x)
            for x in people
        ),
        "invalid participant index",
    )
    starts = [first for first, _ in people]
    require(
        len(starts) == record[3]
        and sorted(set(starts)) == starts
        and sorted({company for _, company in people}) == record[0]
        and all(k in sequence for k in starts)
        and any(sequence.count(k) > 1 for k in starts),
        "unnamed or non-returning representative",
    )


def turn_positions(turns):
    return [ord(name[-1]) - 64 if name.startswith("发言人") else 0 for name, _ in turns]


def collect(encoders):
    options, loss, audit, seen = screen(encoders)
    checks = load(REVIEW)
    require(
        checks["archive"] == sha(pages.OUT.read_bytes())
        and checks["proposal"] == sha(canonical([v[0] for v in options.values()]))
        and set(map(str, options)) == set(checks["reviews"])
        and set(checks["people"])
        == {key for key, r in checks["reviews"].items() if isinstance(r, list)},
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
            not (isinstance(reading, list) and reading[3] > 1),
            not connects,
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
        representatives(meta["roles"], turn_positions(row[-1]), record, checks["people"][str(i)])
        require(
            meta["people"] + int("q" in meta["roles"]) >= 3 or len(meta["roles"]) >= 6,
            "too few turns",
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
        if counts[kind] >= 16 or len(selected) >= LIMIT:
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


def counted_seats(items):
    """Q1 and Q2 can represent one reporter. Only identified people are distinct."""
    return sum(meta["people"] + int("q" in meta["roles"]) >= 3 for _, meta, _ in items)


def build(folder, capture):
    options = collect(tuple(protocol.tokenizers(folder)))
    parent = SimpleNamespace(prior=protocol, SAMPLE=previous.SAMPLE)
    old = store.cross_inputs.facts

    def facts(docs):
        totals = old(docs)
        return totals | {
            "three_labels": totals["three_speakers"],
            "three_speakers": counted_seats(options[0]),
        }

    with (
        patch.object(store.cross_inputs, "facts", facts),
        patch.multiple(
            store,
            previous=parent,
            collect=lambda _: options,
            DATA=DATA,
            LOCAL=LOCAL,
            SAMPLE=SAMPLE,
            REVIEW=REVIEW,
            pages=pages,
        ),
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
