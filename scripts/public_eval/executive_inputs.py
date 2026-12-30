"""One independent window per dated corporate call, with issuer-clustered scoring."""

import argparse
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from scripts.public_eval import anchor_inputs as cluster
from scripts.public_eval import cross_inputs
from scripts.public_eval import (
    executive_articles as article,
)
from scripts.public_eval import (
    executive_panels as pages,
)
from scripts.public_eval import (
    executive_speakers as people,
)
from scripts.public_eval import trio_inputs as prior
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pages.HOME
DATA = HOME / "executive.json"
LOCAL = HOME / "locations.json"
SAMPLE = PUBLIC / "executive-sample.json"
QUESTION_ROLE, QUESTION_EFFECT = prior.QUESTION_ROLE, prior.QUESTION_EFFECT
question = prior.question
LIMIT = 64
PER_ISSUER = 4
USE = {"panel": LIMIT}
DIGITS = re.compile(r"\d+(?:[.]\d+)?")
basic = prior.basic


def history():
    seen, used, before, days, guests = prior.history()
    record = load(prior.SAMPLE)
    require(
        sha(prior.DATA.read_bytes()) == record["material"]
        and sha(prior.LOCAL.read_bytes()) == record["provenance"],
        "unregistered prior sample",
    )
    links = prior.pages.urls()
    for row, loc in zip(load(prior.DATA), load(prior.LOCAL), strict=True):
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(s for _, s in row[-1]))))
        raw = prior.pages.read(loc["id"])
        _, body, _ = prior.speakers.parse(links[loc["id"]], raw)
        require(sha(canonical(body)) == loc["body"], "changed study page")
        days.add((loc["family"], loc["day"]))
        before.add(loc["body"])
        guests.update(prior.speakers.identities(body))
    return seen, used, before, days, guests


def order(s):
    return sha(("executive/13/" + s).encode())


def scope(s):
    # Arabic-number expressions per 100 characters, not the value or its sign.
    return len(DIGITS.findall(s)) * 100 > len(s)


def attrs(turns):
    raw = "".join(q for _, q in turns)
    return [
        len({s for s, _ in turns}),
        not bool(DIGITS.search(raw)),
        bool(basic.CAUSE.search(raw)),
        len(set(prior.selector.owner_inputs.ACTOR.findall(raw))) >= 2,
    ]


def options(host, parts, audit):
    if host == article.COMMERCE:
        for rng, turns in people.prior.windows(parts, audit):
            yield rng, turns, "d" * len(turns), prior.attendees(parts, rng)
    else:
        yield from people.batches(parts, audit)


def select_one(host, parts, group, guests, seen, tokenizers, audit):
    def priority(entry):
        rng, turns, roles, managers = entry
        raw = "".join(t for _, t in turns)
        return (
            bool(managers & guests),
            len(managers) < 2,
            scope(raw),
            not attrs(turns)[1],
            -len(turns),
            -len(managers),
            order(group + str(rng)),
        )

    for rng, turns, roles, managers in sorted(options(host, parts, audit), key=priority):
        full = "".join(t for _, t in turns)
        if (
            len(people.prior.base.PARTS.findall(full)) < len(full) * 0.49
            or cluster.JUNK.search(full)
            or cluster.prior.JUNK.search(full)
        ):
            audit["language"] += 1
            continue
        grams = basic.grams(basic.norm(full))
        if not grams or seen.present(grams):
            audit["old_text"] += 1
            continue
        size = max(
            sum(len(token.encode(v, add_special_tokens=False).ids) for _, v in turns)
            for token in tokenizers
        )
        if size > prior.TOKEN_BUDGET:
            audit["token_limit"] += 1
            continue
        row = [order(group + str(rng) + full), "panel", group, rng, attrs(turns), turns]
        return (
            row,
            grams,
            dict(
                roles=roles,
                tokens=size,
                managers=len(managers),
                earlier=bool(managers & guests),
                dense=scope(full),
            ),
        )
    return None


def collect(tokenizers):
    seen, used, before, days, guests = history()
    losses = Counter()
    audit = Counter()
    items = []
    for i, url in enumerate(pages.urls()):
        html = pages.read(i)
        if not html:
            losses["no_page"] += 1
            continue
        doc = article.parse(url, html)
        if not doc:
            losses["bad_container"] += 1
            continue
        host = urlsplit(url).hostname
        day, title, parts = doc
        institution = people.issuer(title) if host != article.COMMERCE else "event" + str(i)
        if not institution:
            losses["no_issuer"] += 1
            continue
        digest = sha(canonical(parts))
        group = order(digest)
        if digest in before or group in used or (host, day) in days:
            losses["old_page"] += 1
            continue
        before.add(digest)
        selected = select_one(host, parts, group, guests, seen, tokenizers, audit)
        if not selected:
            losses["no_exchange"] += 1
            continue
        row, grams, meta = selected
        origin = dict(id=i, member=order("owner/" + institution), day=day, body=digest, **meta)
        items.append((row, grams, origin))
    result = []
    counts = Counter()
    sessions = set()
    for row, grams, meta in sorted(
        items,
        key=lambda r: (
            r[2]["earlier"],
            r[2]["managers"] < 2,
            r[2]["dense"],
            not r[0][4][1],
            -len(r[0][-1]),
            r[0][0],
        ),
    ):
        issuer = meta["member"]
        # Same quarter, same issuer -> at most one report of that call.
        event = (issuer, meta["day"][:4], (int(meta["day"][5:7]) - 1) // 3)
        if event in sessions or seen.present(grams):
            losses["duplicate"] += 1
        elif counts[issuer] >= PER_ISSUER or len(result) >= LIMIT:
            losses["issuer_cap"] += 1
        else:
            result.append((row, meta, {issuer}))
            sessions.add(event)
            seen.add(grams)
            counts[issuer] += 1
            losses["kept"] += 1
    return sorted(result, key=lambda r: order("assign/" + r[0][0])), losses, audit


def build(folder, capture):
    items, loss, excluded = collect(tuple(prior.tokenizers(folder)))
    bins = cluster.groups(items)
    docs = []
    origins = []
    plan = []
    flags = []
    meta = []
    for i, ((row, src, _), root) in enumerate(zip(items, bins, strict=True)):
        row[4].append(i % 2)
        docs.append(row)
        origins.append(src)
        plan.append(["panel", len(row[-1]), *row[4], root])
        meta.append(
            [
                src["id"],
                src["day"],
                src["roles"] != "d" * len(row[-1]),
                src["tokens"],
                sum(len(s) for _, s in row[-1]),
                row[3],
            ]
        )
        flags.append([src["roles"], src["managers"], src["earlier"], src["dense"]])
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
        prior=sha(prior.SAMPLE.read_bytes()),
    )
    require(sum(loss.values()) == len(pages.urls()), "untracked page")
    if capture:
        for path, content in ((DATA, docs), (LOCAL, origins)):
            if not path.exists():
                with path.open("xb") as f:
                    f.write(canonical(content))
            require(path.read_bytes() == canonical(content), "different selected window")
        save(SAMPLE, record)
    print(len(docs), record["clusters"], record["sources"], loss, excluded)
    return docs, origins, record


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    rows, origins, record = build(a.assets, a.capture)
    if not a.capture:
        require(record == load(SAMPLE), "source drift")
