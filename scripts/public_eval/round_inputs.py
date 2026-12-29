"""One new business discussion per event. Read neither answers nor evaluator predictions."""

import argparse
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from scripts.public_eval import (
    anchor_inputs as selector,
)
from scripts.public_eval import (
    round_panels as pages,
)
from scripts.public_eval import (
    round_speakers as speakers,
)
from scripts.public_eval import (
    scope_inputs as prior,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pages.HOME
SAMPLE = PUBLIC / "round-sample.json"
DATA = HOME / "round.json"
LOCAL = HOME / "positions.json"
QUESTION_ROLE, QUESTION_EFFECT = prior.QUESTION_ROLE, prior.QUESTION_EFFECT
question = prior.question
LIMIT = 160
USE = {"panel": LIMIT}
PER_SITE = 65
TOKEN_BUDGET = 1020
basic = prior.basic


def order(value):
    return sha(("round/10/windows/" + value).encode())


def history():
    seen, used, _, (before, days, events) = prior.history()
    manifest = load(prior.SAMPLE)
    require(
        sha(prior.DATA.read_bytes()) == manifest["material"]
        and sha(prior.LOCAL.read_bytes()) == manifest["provenance"],
        "different earlier windows",
    )
    for row, source in zip(load(prior.DATA), load(prior.LOCAL), strict=True):
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(s for _, s in row[-1]))))
        if row[1] != "panel":
            continue
        raw = prior.pages.read(source["id"])
        p = prior.speakers.paragraphs(prior.speakers.decode(raw))
        require(sha(canonical(p)) == source["body"], "changed ninth source")
        days.add((source["family"], source["day"]))
        events.append(prior.speakers.identities(p))
        before.add(source["body"])
    return seen, used, before, days, events


def tokenizers(folder):
    from tokenizers import Tokenizer

    from scripts.public_eval import blind_model, exchange_readers

    options = load(exchange_readers.MODELS)["q35"]
    for path, expected in [
        (blind_model.WORK / "q4", blind_model.Q4),
        (folder / options["model"], options["files"]),
    ]:
        f = path / "tokenizer.json"
        require(
            f.is_file() and not f.is_symlink() and sha(f.read_bytes()) == expected[f.name],
            "changed tokenizer",
        )
        tok = Tokenizer.from_file(str(f))
        tok.no_padding()
        tok.no_truncation()
        yield tok


def overlap(group, others):
    return any(len(group & s) >= max(2, min(len(group), len(s)) * 0.5) for s in others)


def priority(group, sample):
    loc, turns = sample
    full = "".join(text for _, text in turns)
    names = [v for v, _ in turns]
    return (
        len(set(names)) < 3,
        not any(re.search("[？?]", x) for _, x in turns[:-1]),
        len(set(selector.owner_inputs.ACTOR.findall(full))) < 2,
        not (
            selector.link_inputs.METHOD.search(full) and selector.link_inputs.OUTCOME.search(full)
        ),
        bool(re.search(r"\d", full)),
        -len(turns),
        order(group + str(loc)),
    )


def select(group, parts, seen, encoders):
    for loc, turns in sorted(speakers.windows(parts), key=lambda v: priority(group, v)):
        raw = "".join(text for _, text in turns)
        if not (
            130 <= len(raw) <= 1850
            and all(len(v) <= 850 for _, v in turns)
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
            counter["date" if not day else "body"] += 1
            continue
        stamp = sha(canonical(parts))
        if stamp in before:
            counter["duplicate"] += 1
            continue
        before.add(stamp)
        people = speakers.identities(parts)
        group = order(stamp)
        if group in used or (host, day) in days or overlap(people, events):
            counter["earlier_event"] += 1
            continue
        result = select(group, parts, seen, encoders)
        if not result:
            counter["no_window"] += 1
            continue
        row, grams, n = result
        origin = dict(family=host, day=day, id=i, event=conference, body=stamp, tokens=n)
        pool.append((row, grams, origin, people))

    # No two articles from the same site and day. Cross-site personal overlap
    # is checked before adding the publisher-month sentinel for clustering.
    articles = []
    already = []
    placed = set()

    def rank(x):
        row, _, src, _ = x
        return (row[4][0] < 3, not src["event"], not row[4][1], src["day"][:4] < "2023", row[0])

    for row, grams, source, people in sorted(pool, key=rank):
        host = source["family"]
        day = source["day"]
        counter = counts[host]
        if seen.present(grams):
            counter["similar"] += 1
        elif (host, day) in placed or overlap(people, already):
            counter["same_event"] += 1
        elif len(articles) >= LIMIT or counter["kept"] >= PER_SITE:
            counter["limit"] += 1
        else:
            counter["kept"] += 1
            seen.add(grams)
            placed.add((host, day))
            already.append(people)
            articles.append((row, source, people | {host + day[:7]}))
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
        sources={"panel": prior.cross_inputs.facts(docs)},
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
