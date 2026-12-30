"""Deduplicate business exchanges before generation and group linked participants."""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from scripts.public_eval import anchor_inputs as groups
from scripts.public_eval import cross_inputs
from scripts.public_eval import executive_inputs as previous
from scripts.public_eval import summit_articles as articles
from scripts.public_eval import summit_joint as joint
from scripts.public_eval import summit_panels as pages
from scripts.public_eval import summit_speakers as speakers
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pages.HOME
DATA = HOME / "summit.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "summit-sample.json"
REVIEW = PUBLIC / "summit-intake.json"
QUESTION_ROLE, QUESTION_EFFECT = previous.QUESTION_ROLE, previous.QUESTION_EFFECT
question = previous.question
LIMIT = 96
USE = {"panel": LIMIT}
basic = previous.basic
scope = previous.scope
attrs = previous.attrs


def order(s):
    return sha(("summit/14/" + s).encode())


def history():
    seen, used, before, days, guests = previous.history()
    record = load(previous.SAMPLE)
    require(
        sha(previous.DATA.read_bytes()) == record["material"]
        and sha(previous.LOCAL.read_bytes()) == record["provenance"],
        "different earlier sample",
    )
    urls = previous.pages.urls()
    for row, loc in zip(load(previous.DATA), load(previous.LOCAL), strict=True):
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(t for _, t in row[-1]))))
        url = urls[loc["id"]]
        _, _, body = previous.article.parse(url, previous.pages.read(loc["id"]))
        require(sha(canonical(body)) == loc["body"], "old article changed")
        before.add(loc["body"])
        days.add((urlsplit(url).hostname, loc["day"]))
        guests.update(sha(n.encode()) for n in previous.people.identify(body)[2])
    return seen, used, before, days, guests


def body(i):
    url = pages.urls()[i]
    raw = pages.read(i)
    if not raw:
        return None
    return (
        joint.parse(raw) if urlsplit(url).hostname == articles.JOINT else articles.parse(url, raw)
    )


def signature(group, entry, guests):
    pos, turns, roles, names, firms = entry
    text = "".join(v for _, v in turns)
    return (
        bool({sha(n.encode()) for n in names} & guests),
        len(names) < 2,
        scope(text),
        not attrs(turns)[1],
        not firms and not any(speakers.PICKUP.search(t[:64]) for _, t in turns[1:]),
        -len(turns),
        -len(firms),
        -len(names),
        order(group + str(pos)),
    )


def material(host, parts, group, guests, seen, encoders, audit):
    combined = host == articles.JOINT
    engine = joint if combined else speakers
    options = engine.windows(parts, audit)
    for entry in sorted(options, key=lambda v: signature(group, v, guests)):
        pos, turns, roles, names, firms = entry
        text = "".join(v for _, v in turns)
        if (
            len(speakers.old.base.PARTS.findall(text)) < len(text) * 0.45
            or groups.JUNK.search(text)
            or groups.prior.JUNK.search(text)
        ):
            audit["language"] += 1
            continue
        grams = basic.grams(basic.norm(text))
        if not grams or seen.present(grams):
            audit["duplicate"] += 1
            continue
        size = max(
            sum(len(token.encode(s, add_special_tokens=False).ids) for _, s in turns)
            for token in encoders
        )
        if size > previous.prior.TOKEN_BUDGET:
            audit["too_long"] += 1
            continue
        identities = {sha(v.encode()) for v in names}
        entry = [order(group + str(pos) + text), "panel", group, pos, attrs(turns), turns]
        meta = dict(
            roles=roles,
            tokens=size,
            people=len(names),
            firms=len(firms),
            dense=scope(text),
            earlier=bool(guests & identities),
            named_returns=any(
                k.startswith("发言人") and n > 1 for k, n in Counter(a for a, _ in turns).items()
            ),
        )
        return entry, meta, grams, identities | {order("firm/" + s) for s in firms}
    return None


def screen(encoders):
    seen, used, before, days, guests = history()
    losses = Counter()
    audit = Counter()
    proposals = {}
    for i, url in enumerate(pages.urls()):
        host = urlsplit(url).hostname
        doc = body(i)
        if not doc:
            losses["no_page" if len(pages.archive()[i]) != 64 else "bad_container"] += 1
            continue
        day, _, parts = doc
        digest = sha(canonical(parts))
        group = order(digest)
        if digest in before or group in used or (host, day) in days:
            losses["old"] += 1
            continue
        before.add(digest)
        result = material(host, parts, group, guests, seen, encoders, audit)
        if not result:
            losses["no_exchange"] += 1
            continue
        row, meta, grams, actors = result
        proposals[i] = (
            row,
            dict(id=i, day=day, body=digest, joint=host == articles.JOINT, **meta),
            grams,
            actors,
        )
    return proposals, losses, audit, seen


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
    for i, (row, meta, grams, actors) in options.items():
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
        if counts[kind] >= (32 if kind else 64):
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
        and (not meta["joint"] or (not links and len(companies) >= 2 and responding >= 2)),
        "invalid audited boundary",
    )


def build(folder, capture):
    items, loss, excluded = collect(tuple(previous.prior.tokenizers(folder)))
    bins = groups.groups(items)
    docs = []
    origins = []
    plan = []
    flags = []
    meta = []
    counter = Counter()
    for (row, src, _), root in zip(items, bins, strict=True):
        kind = src["joint"]
        row[4].append(counter[kind] % 2)
        counter[kind] += 1
        docs.append(row)
        origins.append(src)
        plan.append(["panel", len(row[-1]), *row[4], root])
        meta.append(
            [src["id"], src["day"], kind, src["tokens"], sum(len(s) for _, s in row[-1]), row[3]]
        )
        flags.append(
            [
                src["roles"],
                src["people"],
                src["earlier"],
                src["dense"],
                src["firms"],
                src["named_returns"],
            ]
        )
    record = dict(
        n=len(items),
        clusters=len(set(bins)),
        losses=loss,
        checks=flags,
        metadata=meta,
        schedule=plan,
        boundaries=excluded,
        sources={"panel": cross_inputs.facts(docs)},
        material=sha(canonical(docs)),
        provenance=sha(canonical(origins)),
        pages=sha(pages.OUT.read_bytes()),
        prior=sha(previous.SAMPLE.read_bytes()),
        intake=sha(REVIEW.read_bytes()),
    )
    require(sum(loss.values()) == len(pages.urls()), "untracked page")
    if capture:
        for path, content in ((DATA, docs), (LOCAL, origins)):
            if not path.exists():
                with path.open("xb") as f:
                    f.write(canonical(content))
            require(path.read_bytes() == canonical(content), "different choice")
        save(SAMPLE, record)
    print(len(docs), record["clusters"], record["sources"], loss)
    return docs, origins, record


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    _, _, roster = build(a.assets, a.capture)
    if not a.capture:
        require(roster == load(SAMPLE), "source drift")
