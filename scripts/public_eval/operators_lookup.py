"""Last turn of each verified company representative in a continuous passage.

This supplementary audit tests local navigation to known targets. It never
relies on a model answer, never assigns a duty and never evaluates user clicks.
"""

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

from scripts.public_eval import operators_boundaries as boundaries
from scripts.public_eval import operators_inputs as src
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "operators-lookup.json"
PLAN = PUBLIC / "operators-lookup-plan.md"
FEATURE = ROOT / "src/meeting_agent/web/studio/speaker-search.js"
RUN = Path(__file__).with_name("speaker_lookup.mjs")
SIZE = 6


def passage(parts, locations):
    labels, known, _ = src.speakers.identify(parts)
    with src.speakers.names():
        complete = src.speakers.old.complete(parts, labels, known, Counter())
    key = list(labels)
    first = key.index(locations[0])
    last = first + len(locations)
    require(
        key[first:last] == locations and all(complete[first:last]) and last <= len(complete),
        "wrong source interval",
    )
    start = first
    while start > 0 and complete[start - 1]:
        start -= 1
    while last < len(complete) and complete[last]:
        last += 1
    return [[name, body] for _, _, name, body in complete[start:last]], first - start


def extract():
    require(boundaries.replies() == load(boundaries.ACTIVITY), "business responses changed")
    docs = load(src.DATA)
    people = load(src.REVIEW)["people"]
    work = []
    heads = []
    for sample, entry in zip(docs, load(src.LOCAL), strict=True):
        day, _, parts = src.body(entry["id"])
        turns, indices, _ = boundaries.rebuild(parts, entry, sample[3])
        require(day == entry["day"] and turns == sample[-1], "moved conversation")
        lines, shift = passage(parts, indices)
        labels = [lines[shift + pos - 1][0] for pos, _ in people[str(entry["id"])]]
        work.append([lines, labels])
        heads.append([len(lines), shift])
    result = json.loads(
        subprocess.check_output(["node", str(RUN)], input=json.dumps(work).encode(), cwd=ROOT)
    )
    for (lines, names), records in zip(work, result, strict=True):
        for who, (ordered, _) in zip(names, records, strict=True):
            require(
                ordered
                == [i for i, (name, _) in enumerate(lines, 1) if name.strip() == who.strip()],
                "incomplete paging",
            )
    return [[*head, groups] for head, groups in zip(heads, result, strict=True)]


def totals(data):
    boundaries.verify()
    sample = load(src.SAMPLE)
    recorded = load(boundaries.OUT)["receipts"]
    people = load(src.REVIEW)["people"]
    count = Counter()
    pages = Counter()
    for (size, base, groups), receipt in zip(data, recorded, strict=True):
        article, _, _, _, identities = receipt
        require(
            type(size) is int and type(base) is int and 0 <= base <= size - len(identities),
            "invalid extension",
        )
        count["turns"] += size
        count["longer"] += size > len(identities)
        for (pos, _), (by_name, contains) in zip(people[str(article)], groups, strict=True):
            for found in (by_name, contains):
                require(
                    found == sorted(set(found))
                    and all(type(i) is int and 1 <= i <= size for i in found),
                    "bad turn locations",
                )
            require(
                [i - base for i in by_name if base < i <= base + len(identities)]
                == [j for j, v in enumerate(identities, 1) if v == pos]
                and set(by_name) <= set(contains),
                "bad speaker matches",
            )
            count["actors"] += 1
            if len(by_name) < 2:
                continue
            count["repeated"] += 1
            previous = contains[:SIZE]
            target = by_name[-1]
            n = (len(by_name) - 1) // SIZE
            pages[str(n)] += 1
            count["old_first"] += target in previous
            count["new_first"] += n == 0
            count["other_mentions"] += len(contains) - len(by_name)
            count["extra_people"] += len(contains) > len(by_name)
            count["listed"] += len(by_name)
            if target - by_name[0] > 4:
                count["distant"] += 1
                count["distant_old"] += target in previous
                count["distant_first"] += n == 0
                count["distant_reachable"] += target in by_name
    return dict(sources=sample["n"], counts=count, next_steps=pages)


def study(rows):
    return dict(
        sample=sha(src.SAMPLE.read_bytes()),
        roster=sha(boundaries.OUT.read_bytes()),
        plan=sha(PLAN.read_bytes()),
        locator=sha(FEATURE.read_bytes()),
        run=sha(RUN.read_bytes()),
        rows=rows,
        results=totals(rows),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    new = p.parse_args().capture
    report = study(extract() if new else load(OUT)["rows"])
    if new:
        save(OUT, report)
    require(report == load(OUT), "different search observations")
    print(report["results"])
