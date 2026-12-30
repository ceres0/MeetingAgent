"""Recover the boundaries independently, retaining only ordered, anonymous receipts."""

import argparse
from collections import Counter
from datetime import date
from itertools import pairwise
from urllib.parse import urlsplit

from scripts.public_eval import summit_inputs as src
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "summit-boundaries.json"


def rebuild(parts, origin, span):
    start, end = span
    turns = []
    ids = {}
    places = []
    if origin["joint"]:
        chunk = parts[start - 1 : end]
        require(chunk and all(chunk), "gap in joint discussion")
        for i, (where, firm, name, question, answer) in enumerate(chunk):
            person = ids.setdefault(name, "发言人" + chr(66 + 2 * i) + "（" + firm + "）")
            require(
                person.endswith("（" + firm + "）"), "same signature for different organizations"
            )
            turns.append(["提问" + chr(65 + 2 * i), question])
            turns.append([person, answer])
            places.append(where)
        require(all(b - a == -2 for a, b in pairwise(places)), "nonconsecutive question pairs")
    else:
        labels, _, _ = src.speakers.identify(parts)
        places = [j for j in labels if start - 1 <= j < end]
        require(end in labels and places[0] == start - 1, "unclosed last speaker")
        raw = []
        for i, (j, k) in enumerate(pairwise(places + [end])):
            who = labels[j][0]
            if not src.speakers.generic(who):
                ids.setdefault(who, "发言人" + chr(65 + i))
            content = labels[j][1] + "".join(parts[j + 1 : k])
            require(src.speakers.old.permitted(content), "interrupted turn")
            raw.append((who, content))
        for i, (name, text) in enumerate(raw):
            for n in sorted(ids, key=lambda v: (-len(v), v)):
                text = text.replace(n, ids[n])
            turns.append([ids.get(name, "提问" + chr(65 + i)), text])
    return turns, places, list(ids)


def collect():
    sample = load(src.SAMPLE)
    require(
        sample["material"] == sha(src.DATA.read_bytes())
        and sample["provenance"] == sha(src.LOCAL.read_bytes()),
        "changed source set",
    )
    roster = {}
    marks = []
    for row, info in zip(load(src.DATA), load(src.LOCAL), strict=True):
        n = info["id"]
        day, _, parts = src.body(n)
        require(day == info["day"] and info["body"] == sha(canonical(parts)), "article moved")
        turns, places, names = rebuild(parts, info, row[3])
        require(
            turns == row[-1] and row[4][:4] == src.attrs(turns) and info["people"] == len(names),
            "failed to recover dialogue",
        )
        people = [roster.setdefault(name, len(roster) + 1) for name in names]
        marks.append([n, places, people, sha(canonical(row))])
    return dict(sample=sha(src.SAMPLE.read_bytes()), receipts=marks)


def verify():
    proof = load(OUT)
    s = load(src.SAMPLE)
    urls = src.pages.urls()
    index = src.pages.archive()
    review = load(src.REVIEW)
    require(
        proof["sample"] == sha(src.SAMPLE.read_bytes())
        and s["intake"] == sha(src.REVIEW.read_bytes())
        and s["prior"] == sha(src.previous.SAMPLE.read_bytes())
        and s["pages"] == review["archive"] == sha(src.pages.OUT.read_bytes())
        and sum(s["losses"].values()) == len(urls)
        and len(s["schedule"])
        == s["n"]
        == s["losses"]["kept"]
        == len(s["metadata"])
        == len(s["checks"])
        == len(proof["receipts"]),
        "cohort changed",
    )
    keys = set()
    events = set()
    known = set()
    connected = []
    counts = Counter()
    old = set()
    for i, (meta, check, plan, receipt) in enumerate(
        zip(s["metadata"], s["checks"], s["schedule"], proof["receipts"], strict=True)
    ):
        k, day, pairs, tokens, size, span = meta
        seq, persons, overlap, dense, firms, returns = check
        tag, places, people, digest = receipt
        first, last = span
        audit = review["reviews"][str(k)]
        src.validate(dict(roles=seq, people=persons, joint=pairs), audit)
        orgs, event, _, _ = audit
        num = len(seq)
        require(
            0 <= k < len(urls)
            and k == tag
            and k not in keys
            and len(index[k]) == 64
            and len(digest) == 64
            and event not in events
            and date(2018, 1, 1) <= date.fromisoformat(day) <= date(2026, 12, 30)
            and 155 <= size <= 1600
            and 1 <= tokens <= src.previous.prior.TOKEN_BUDGET
            and pairs == (urlsplit(urls[k]).hostname == src.articles.JOINT)
            and type(pairs) is bool
            and persons == len(set(people)) == len(people)
            and all(type(v) is int and v > 0 for v in people + places)
            and plan[0] == "panel"
            and plan[1] == num
            and 4 <= num <= 8
            and plan[2] == persons + seq.count("q")
            and all(type(v) is bool for v in (*plan[3:6], dense, overlap, returns))
            and plan[6] == counts[pairs] % 2
            and returns == (persons < num - seq.count("q")),
            "wrong membership",
        )
        if pairs:
            require(
                seq == "qa" * len(places)
                and last - first + 1 == len(places)
                and first >= 1
                and 2 <= firms == len(orgs) <= persons
                and all(x - y == 2 for x, y in pairwise(places)),
                "wrong question or firm order",
            )
        else:
            require(
                num == len(places)
                and places == sorted(set(places))
                and places[0] == first - 1
                and places[-1] < last
                and set(seq) <= {"d", "q"}
                and firms == 0
                and returns
                and (num >= 6 or persons + int("q" in seq) >= 3),
                "wrong roundtable",
            )
        keys.add(k)
        events.add(event)
        counts[pairs] += 1
        known.update(people)
        if overlap:
            old.add(i)
        connected.append(
            (None, None, {"p" + str(k) for k in people} | {"f" + str(o) for o in orgs})
        )
    require(
        known == set(range(1, len(known) + 1))
        and src.groups.groups(connected) == [z[-1] for z in s["schedule"]]
        and len(set(z[-1] for z in s["schedule"])) == s["clusters"]
        and counts[True] <= 32
        and counts[False] <= 64,
        "changed clusters",
    )
    require(
        s["sources"]["panel"]
        == dict(
            n=s["n"],
            groups=s["n"],
            turns=Counter(str(k[1]) for k in s["schedule"]),
            without_digits=sum(k[3] for k in s["schedule"]),
            three_speakers=sum(k[2] >= 3 for k in s["schedule"]),
            participant_cue=sum(k[5] for k in s["schedule"]),
            causal_cue=sum(k[4] for k in s["schedule"]),
        ),
        "wrong composition",
    )
    return old


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, collect())
    print(len(verify()), "historical name overlaps")
