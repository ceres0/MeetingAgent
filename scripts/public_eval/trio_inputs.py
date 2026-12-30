"""Sample one contiguous 3+ participant window per admitted article without any model response."""

import argparse
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from scripts.public_eval import (
    anchor_inputs as selector,
)
from scripts.public_eval import (
    trio_panels as pages,
)
from scripts.public_eval import (
    trio_speakers as speakers,
)
from scripts.public_eval import (
    turns_inputs as prior,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pages.HOME
SAMPLE = PUBLIC / "trio-sample.json"
DATA = HOME / "trio.json"
LOCAL = HOME / "positions.json"
QUESTION_ROLE, QUESTION_EFFECT = prior.QUESTION_ROLE, prior.QUESTION_EFFECT
question = prior.question
LIMIT = 96
USE = {"panel": LIMIT}
PER_SITE = 30
TOKEN_BUDGET = 1020
basic = prior.basic


def order(value):
    return sha(("trio/12/windows/" + value).encode())


def history():
    seen, used, before, days, events = prior.history()
    manifest = load(prior.SAMPLE)
    require(
        sha(prior.DATA.read_bytes()) == manifest["material"]
        and sha(prior.LOCAL.read_bytes()) == manifest["provenance"],
        "different earlier windows",
    )
    urls = prior.pages.urls()
    for row, source in zip(load(prior.DATA), load(prior.LOCAL), strict=True):
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(s for _, s in row[-1]))))
        if row[1] != "panel":
            continue
        raw = prior.pages.read(source["id"])
        _, p, _ = prior.speakers.parse(urls[source["id"]], raw)
        require(sha(canonical(p)) == source["body"], "changed eleventh source")
        days.add((source["family"], source["day"]))
        events.update(prior.speakers.identities(p))
        before.add(source["body"])
    return seen, used, before, days, events


tokenizers = prior.tokenizers


def priority(group, sample):
    # Give a complete non-numeric discussion priority over a longer quantitative one.
    previous = prior.priority(group, sample)
    speakers_count = len(set(k for k, _ in sample[1]))
    return (
        previous[4],
        *previous[1:4],
        -speakers_count,
        previous[5],
        order(group + str(sample[0])),
    )


def attendees(parts, loc):
    labels = speakers.identify(parts)[0]
    return {
        sha(v.encode())
        for j, (v, _) in labels.items()
        if loc[0] - 1 <= j < loc[-1] and not speakers.general(v)
    }


def select(group, parts, seen, encoders, audit, excluded):
    for loc, turns in sorted(speakers.windows(parts, audit), key=lambda v: priority(group, v)):
        if excluded and attendees(parts, loc) & excluded:
            audit["guest_seen"] += 1
            continue
        raw = "".join(text for _, text in turns)
        if not (
            130 <= len(raw) <= speakers.MAX_WINDOW
            and all(len(v) <= speakers.MAX_ONE for _, v in turns)
            and len(speakers.base.PARTS.findall(raw)) >= len(raw) * 0.49
        ):
            continue
        if selector.JUNK.search(raw) or selector.prior.JUNK.search(raw):
            continue
        grams = basic.grams(basic.norm(raw))
        if not grams or seen.present(grams):
            continue
        n = max(
            sum(len(tok.encode(v, add_special_tokens=False).ids) for _, v in turns)
            for tok in encoders
        )
        if n > TOKEN_BUDGET:
            audit["token_cap"] += 1
            continue
        attrs = [
            len(set(k for k, _ in turns)),
            not bool(re.search(r"\d", raw)),
            bool(basic.CAUSE.search(raw)),
            len(set(selector.owner_inputs.ACTOR.findall(raw))) >= 2,
        ]
        return [order(group + str(loc) + raw), "panel", group, loc, attrs, turns], grams, n
    return None


def shortlist(encoders):
    seen, used, before, days, events = history()
    counts = defaultdict(Counter)
    pool = []
    audit = Counter()
    for i, url in enumerate(pages.urls()):
        host = urlsplit(url).hostname
        counter = counts[host]
        raw = pages.read(i)
        if not raw:
            counter["unavailable"] += 1
            continue
        day, parts, conference = speakers.parse(url, raw)
        if not day or not parts:
            counter["body" if not parts else "date"] += 1
            continue
        stamp = sha(canonical(parts))
        if stamp in before:
            counter["duplicate"] += 1
            continue
        before.add(stamp)
        people = speakers.identities(parts)
        group = order(stamp)
        if not people:
            counter["no_name"] += 1
            continue
        outside = people & events
        if group in used or (host, day) in days or len(outside) > 1:
            counter["earlier_event"] += 1
            continue
        result = select(group, parts, seen, encoders, audit, outside)
        if not result:
            counter["no_window"] += 1
            continue
        row, grams, n = result
        origin = dict(
            family=host,
            day=day,
            id=i,
            event=conference,
            body=stamp,
            tokens=n,
            other_guest=bool(outside),
            lag=speakers.trio_articles.offset(url, day),
            media=any(
                speakers.general(v)
                for k, (v, _) in speakers.identify(parts)[0].items()
                if row[3][0] - 1 <= k < row[3][1]
            ),
        )
        pool.append((row, grams, origin, people))

    # No two articles from the same site and day. Cross-site personal overlap
    # is checked before adding the publisher-month sentinel for clustering.
    articles = []
    already = set()
    placed = set()

    def rank(x):
        row, _, src, _ = x
        return (
            bool(src["other_guest"] or src["lag"]),
            row[4][0] < 4,
            src["media"],
            not src["event"],
            not row[4][1],
            src["day"][:4] < "2023",
            row[0],
        )

    for row, grams, source, people in sorted(pool, key=rank):
        host = source["family"]
        day = source["day"]
        counter = counts[host]
        if seen.present(grams):
            counter["similar"] += 1
        elif (host, day) in placed or people & already:
            counter["same_event"] += 1
        elif len(articles) >= LIMIT or counter["kept"] >= PER_SITE:
            counter["limit"] += 1
        else:
            counter["kept"] += 1
            seen.add(grams)
            placed.add((host, day))
            already.update(people)
            articles.append((row, source, {host + day[:7]}))
    articles.sort(key=lambda x: order("schedule/" + x[0][0]))
    return articles, counts, audit


def build(folder):
    rows, losses, audit = shortlist(tuple(tokenizers(folder)))
    clusters = selector.groups(rows)
    docs = []
    provenance = []
    plan = []
    metadata = []
    for i, ((row, source, _), series) in enumerate(zip(rows, clusters, strict=True)):
        row[4].append(i % 2)
        plan.append(["panel", len(row[-1]), *row[4], series])
        metadata.append(
            [
                source["id"],
                source["day"],
                source["event"],
                source["tokens"],
                sum(len(s) for _, s in row[-1]),
                row[3],
            ]
        )
        docs.append(row)
        provenance.append(source)
    info = dict(
        n=len(docs),
        clusters=len(set(clusters)),
        schedule=plan,
        metadata=metadata,
        losses=losses,
        boundaries=audit,
        checks=[[x["other_guest"], x["lag"]] for x in provenance],
        prior=sha(prior.SAMPLE.read_bytes()),
        sources={"panel": prior.prior.prior.cross_inputs.facts(docs)},
        pages=sha(pages.OUT.read_bytes()),
        material=sha(canonical(docs)),
        provenance=sha(canonical(provenance)),
    )
    require(sum(sum(v.values()) for v in losses.values()) == len(pages.urls()), "untracked page")
    for path, val in [(DATA, docs), (LOCAL, provenance)]:
        if not path.exists():
            with path.open("xb") as f:
                f.write(canonical(val))
        require(path.read_bytes() == canonical(val), "could not reproduce inputs")
    save(SAMPLE, info)
    print(info["sources"], losses, info["clusters"])


if __name__ == "__main__":
    from pathlib import Path

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reader_assets", type=Path)
    build(p.parse_args().reader_assets)
