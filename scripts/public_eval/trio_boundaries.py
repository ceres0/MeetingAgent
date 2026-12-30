"""Reconcile the twelfth study's dated source locations and speaker turns."""

import argparse
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from scripts.public_eval import trio_inputs as material
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "trio-boundaries.json"


def collect():
    p = load(material.SAMPLE)
    urls = material.pages.urls()
    require(
        p["material"] == sha(material.DATA.read_bytes())
        and p["provenance"] == sha(material.LOCAL.read_bytes()),
        "changed sources",
    )
    receipts = []
    used = set()
    historical = material.history()[-1]
    for doc, origin in zip(load(material.DATA), load(material.LOCAL), strict=True):
        src = origin["id"]
        raw = material.pages.read(src)
        day, parts, event = material.speakers.parse(urls[src], raw)
        require(
            day == origin["day"]
            and event == origin["event"]
            and origin["body"] == sha(canonical(parts))
            and (doc[3], doc[-1]) in list(material.speakers.windows(parts)),
            "changed selection",
        )
        labels, names, people = material.speakers.identify(parts)
        identities = material.speakers.identities(parts)
        require(identities and not (used & identities), "repeated speaker or ambiguous name")
        require(
            len(identities & historical) <= 1
            and not (material.attendees(parts, doc[3]) & historical)
            and bool(identities & historical) == origin["other_guest"]
            and material.speakers.trio_articles.offset(urls[src], day) == origin["lag"],
            "inconsistent guest separation",
        )
        used.update(identities)
        a, b = doc[3]
        where = [j for j in labels if a - 1 <= j < b]
        require(
            len(where) == len(doc[-1])
            and where[0] + 1 == a
            and b in labels
            and labels[b][0] in names,
            "incomplete boundaries",
        )
        roles = [labels[k][0] for k in where]
        require(
            len(set(roles)) == doc[4][0]
            and any(
                roles.count(v) > 1 and (not material.speakers.general(v) or v == "主持人")
                for v in roles
            )
            and len(people.intersection(roles)) >= 1,
            "unverified speaker",
        )
        # Recreate each turn from the designated first paragraph and every
        # continuation through the paragraph before the next signature.
        aligned = []
        for j, (first, after) in enumerate(zip(where, [*where[1:], b], strict=True)):
            original = labels[first][1] + "".join(parts[first + 1 : after])
            require(
                material.speakers.permitted(original)
                and len(original) <= material.speakers.MAX_ONE,
                "embedded or incomplete speech",
            )
            aligned.append((first, after, roles[j], original))
        require(doc[-1] == material.speakers.prior.render(aligned), "wrong signature or text")
        receipts.append(
            [
                src,
                where,
                len(set(roles) & people),
                sum(material.speakers.general(k) for k in set(roles)),
                sha(canonical(doc)),
                [origin["other_guest"], origin["lag"]],
            ]
        )
    return dict(sample=sha(material.SAMPLE.read_bytes()), receipts=receipts)


def verify():
    sample = load(material.SAMPLE)
    receipt = load(OUT)
    urls = material.pages.urls()
    archive = material.pages.archive()
    require(
        sample["pages"] == sha(material.pages.OUT.read_bytes())
        and receipt["sample"] == sha(material.SAMPLE.read_bytes())
        and sample["prior"] == sha(material.prior.SAMPLE.read_bytes()),
        "wrong source manifest",
    )
    n = sample["n"]
    plan = sample["schedule"]
    require(
        n
        == len(plan)
        == len(sample["metadata"])
        == len(sample["checks"])
        == len(receipt["receipts"])
        and 0 < n <= material.LIMIT
        and {x[-1] for x in plan} == set(range(1, sample["clusters"] + 1)),
        "incomplete schedule",
    )
    used = set()
    seen = set()
    press = set()
    groups = Counter()
    bands = {}
    for i, (row, meta, line) in enumerate(
        zip(plan, sample["metadata"], receipt["receipts"], strict=True)
    ):
        amount, people = row[1:3]
        source, day, event, tokens, count, bounds = meta
        tag, starts, named, media, digest, extras = line
        require(
            extras == sample["checks"][i]
            and type(extras[0]) is bool
            and type(extras[1]) is int
            and extras[1] in (0, 1, 2),
            "changed sampling flags",
        )
        host = urlsplit(urls[source]).hostname
        month = bands.setdefault((host, day[:7]), len(bands) + 1)
        require(
            0 <= source < len(urls)
            and month == row[-1]
            and source not in used
            and tag == source
            and archive[source] not in material.pages.prior.ERRORS
            and (host, day) not in seen
            and date(2018, 1, 1) <= date.fromisoformat(day) <= date(2026, 12, 28)
            and type(event) is bool
            and 1 <= tokens <= material.TOKEN_BUDGET
            and 130 <= count <= material.speakers.MAX_WINDOW,
            "bad document receipt",
        )
        require(
            row[0] == "panel"
            and 3 <= people < amount
            and 4 <= amount <= 8
            and all(type(f) is bool for f in row[3:6])
            and row[6] == i % 2
            and 1 <= named <= people - media
            and media in (0, 1)
            and len(digest) == 64
            and (not extras[1] or host == "www.chinaventure.com.cn")
            and len(starts) == amount
            and starts == sorted(set(starts))
            and 0 <= starts[0] == bounds[0] - 1
            and starts[-1] < bounds[1],
            "missing boundary",
        )
        require(all(type(k) is int and k >= 0 for k in starts), "unverified boundaries")
        used.add(source)
        seen.add((host, day))
        groups[host] += 1
        if media:
            press.add(i)
    for site, total in Counter(urlsplit(u).hostname for u in urls).items():
        losses = sample["losses"][site]
        require(
            all(type(v) is int and v >= 0 for v in losses.values())
            and sum(losses.values()) == total
            and losses.get("kept", 0) == groups[site] <= material.PER_SITE,
            "unexplained source losses",
        )
    counts = sample["sources"]["panel"]
    require(
        counts
        == dict(
            n=n,
            groups=n,
            turns=Counter(str(v[1]) for v in plan),
            without_digits=sum(v[3] for v in plan),
            three_speakers=sum(v[2] >= 3 for v in plan),
            participant_cue=sum(v[5] for v in plan),
            causal_cue=sum(v[4] for v in plan),
        ),
        "inconsistent composition",
    )
    return press


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, collect())
    print(len(verify()), "windows with a host or publisher label")
