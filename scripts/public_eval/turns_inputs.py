"""One window per page, one appearance per identified speaker, site and day."""

import argparse
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from scripts.public_eval import (
    anchor_inputs as selector,
)
from scripts.public_eval import (
    round_inputs as prior,
)
from scripts.public_eval import (
    turns_panels as pages,
)
from scripts.public_eval import (
    turns_speakers as speakers,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pages.HOME
SAMPLE = PUBLIC / "turns-sample.json"
DATA = HOME / "turns.json"
LOCAL = HOME / "positions.json"
QUESTION_ROLE, QUESTION_EFFECT = prior.QUESTION_ROLE, prior.QUESTION_EFFECT
question = prior.question
LIMIT = 128
USE = {"panel": LIMIT}
PER_SITE = 38
TOKEN_BUDGET = 1020
basic = prior.basic


def order(value):
    return sha(("turns/11/windows/" + value).encode())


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
        require(sha(canonical(p)) == source["body"], "changed tenth source")
        days.add((source["family"], source["day"]))
        events.append(prior.speakers.identities(p))
        before.add(source["body"])
    return seen, used, before, days, set().union(*events)


tokenizers = prior.tokenizers


def priority(group, sample):
    # Preserve the same preferences within an article, with a fresh tie break.
    return prior.priority(group, sample)[:-1] + (order(group + str(sample[0])),)


def select(group, parts, seen, encoders):
    for loc, turns in sorted(speakers.windows(parts), key=lambda v: priority(group, v)):
        raw = "".join(text for _, text in turns)
        if not (
            130 <= len(raw) <= 1420
            and all(len(v) <= 800 for _, v in turns)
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
        if group in used or (host, day) in days or people & events:
            counter["earlier_event"] += 1
            continue
        result = select(group, parts, seen, encoders)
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
            media=any(
                speakers.REPORTER.fullmatch(v)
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
            row[4][0] < 3,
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
    return articles, counts


def build(folder):
    rows, losses = shortlist(tuple(tokenizers(folder)))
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
        prior=sha(prior.SAMPLE.read_bytes()),
        sources={"panel": prior.prior.cross_inputs.facts(docs)},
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
