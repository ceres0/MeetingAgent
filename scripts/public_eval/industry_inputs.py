"""Close the fourteenth cohort before using the same extraction and token limits."""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import industry_articles as articles
from scripts.public_eval import industry_company as joint
from scripts.public_eval import industry_panels as pages
from scripts.public_eval import summit_inputs as previous
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = pages.HOME
DATA = HOME / "industry.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "industry-sample.json"
REVIEW = PUBLIC / "industry-intake.json"
QUESTION_ROLE, QUESTION_EFFECT = previous.QUESTION_ROLE, previous.QUESTION_EFFECT
question = previous.question
LIMIT = 120
USE = {"panel": LIMIT}
basic = previous.basic
scope = previous.scope
attrs = previous.attrs
groups = previous.groups
speakers = previous.speakers


def order(s):
    return sha(("industry/15/" + s).encode())


protocol = previous.previous.prior


def history():
    from scripts.public_eval.summit_boundaries import rebuild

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
    url = pages.urls()[i]
    raw = pages.read(i)
    if not raw:
        return None
    return (
        joint.parse(raw) if urlsplit(url).hostname == articles.JOINT else articles.parse(url, raw)
    )


def screen(encoders):
    # Offline single-process adapters. Prior receipts and the live service
    # are never modified. Reuse both the token test and the duplicate check.
    past = history()
    with patch.multiple(
        previous,
        history=lambda: past,
        pages=pages,
        body=body,
        joint=joint,
        articles=articles,
        order=order,
    ):
        return previous.screen(encoders)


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
        return meta["earlier"], meta["dense"], not row[4][1], -len(row[-1]), row[0]

    for i in sorted(options, key=priority):
        row, meta, grams, actors = options[i]
        record = checks["reviews"][str(i)]
        if isinstance(record, str):
            require(
                record in ("roster", "speech", "business", "duplicate", "old_event", "obscured"),
                "bad exclusion",
            )
            loss["audit_" + record] += 1
            continue
        validate(meta, record)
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
        kind = meta["joint"]
        if counts[kind] >= 60:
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


def validate(meta, record):
    require(isinstance(record, list) and len(record) == 4, "missing review")
    companies, event, links, responding = record
    size = len(meta["roles"])
    require(
        isinstance(companies, list)
        and companies
        and all(type(n) is int and n > 0 for n in companies)
        and sorted(set(companies)) == companies
        and type(event) is int
        and event > 0
        and type(responding) is int
        and 1 <= responding <= meta["people"]
        and all(type(n) is int and 2 <= n <= size for n in links)
        and sorted(set(links)) == links
        and (
            not meta["joint"]
            or (
                not links
                and len(companies) == 1
                and responding == meta["people"]
                and responding >= 2
            )
        ),
        "invalid audited boundary",
    )


def build(folder, capture):
    options = collect(tuple(protocol.tokenizers(folder)))
    parent = SimpleNamespace(prior=protocol, SAMPLE=previous.SAMPLE)
    with patch.multiple(
        previous,
        previous=parent,
        collect=lambda _: options,
        DATA=DATA,
        LOCAL=LOCAL,
        SAMPLE=SAMPLE,
        REVIEW=REVIEW,
        pages=pages,
    ):
        return previous.build(folder, capture)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    _, _, roster = build(a.assets, a.capture)
    if not a.capture:
        require(roster == load(SAMPLE), "source drift")
