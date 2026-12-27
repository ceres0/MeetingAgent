"""Publish aggregates and a self-contained anonymized task sheet, never raw meeting text."""

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.inquiry_archive import WORK

ROOT = Path(__file__).parent
OUT = PUBLIC / "reader.json"
STUDY = PUBLIC.parent / "reader-study.html"
ARMS = ("search", "prior", "id", "number")
GROUPS = ("i18n", "apa")
EVENTS = {"closed", "reopened"}


def reader_case(rows):
    start = date.fromisoformat(rows["start"])

    def step(row):
        return [(date.fromisoformat(row[0]) - start).days, row[1]]

    return [step(x) for x in rows["rows"]]


def build():
    report = {}
    sample = []
    for group in GROUPS:
        runs = {a: json.loads((WORK / f"reader-{group}-{a}.json").read_text()) for a in ARMS}
        report[group] = {a: r["summary"] for a, r in runs.items()}
        if runs["number"]["cases"] != runs["id"]["cases"]:
            raise ValueError("number does not reach the trusted task baseline")
        effort = Counter()
        eligible = {True: [], False: []}
        for key, base in sorted(runs["search"]["cases"].items()):
            new = runs["number"]["cases"][key]
            if new["latest"] != base["latest"] or new["start"] != base["start"]:
                raise ValueError("unmatched inputs")
            delta = len(new["rows"]) - len(base["rows"])
            effort["more" if delta > 0 else "less" if delta < 0 else "equal"] += 1
            # Do not give the reader an unsolvable problem. In both arms the
            # latest event must be shown, or there must be no later event.
            if any(row["latest"] and row["latest"] not in row["rows"] for row in [base, new]):
                continue
            if len(base["rows"]) < 3 or len(new["rows"]) < 2:
                continue
            row = [reader_case(base), reader_case(new)]
            pool = eligible[bool(base["latest"])]
            if row not in pool and row not in sample:
                pool.append(row)
        report[group]["comparison"] = effort
        for positive in (True, False):
            sample.extend(eligible[positive][: 6 if group == "i18n" else 2])
    return {"results": report, "exercise": sample}


def check(bundle):
    expected = {"i18n": (279, 242), "apa": (50, 4)}
    for g in GROUPS:
        rows = bundle["results"][g]
        assert len({rows[k]["sample"] for k in ARMS}) == 1
        total, found = expected[g]
        assert sum(rows["comparison"].values()) == total
        for k in ARMS:
            c = rows[k]["counts"]
            assert c["no_notice"] + c["with_event"] == total == c["total"]
            assert c["found"] <= found == c["with_event"]
            assert c["negative_clear"] == c["no_notice"] and c["unsupported"] == 0
            assert not c.get("unsafe") and not c.get("wrong_task")
            if k in {"id", "number"}:
                assert c["task"] == total and c["found"] == found
                assert c["cards"] == rows["id"]["counts"]["cards"]
    sample = bundle["exercise"]
    assert len(sample) == len(set(map(str, sample))) == 16
    signs = []
    for pair in sample:
        labels = []
        assert len(pair) == 2
        for rows in pair:
            assert 2 <= len(rows) <= 240
            assert all(
                type(day) is int
                and -1200 <= day <= 1200
                and kind in EVENTS | {"opened", "summary", "mention"}
                for day, kind in rows
            )
            labels.append(
                max((day for day, kind in rows if kind in EVENTS and day > 0), default=None)
            )
        assert labels[0] == labels[1]
        signs.append(bool(labels[0]))
    assert sum(signs) == 8 and sum(signs[::2]) == 4
    assert not re.search(r"https?:|@|ACTION-|20\d\d-\d\d", json.dumps(sample))


def render(bundle):
    template = (ROOT / "reader_template.html").read_text()
    return template.replace("__STUDY__", json.dumps(bundle["exercise"], separators=(",", ":")))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    opts = p.parse_args()
    report = build() if opts.write else json.loads(OUT.read_text())
    check(report)
    if opts.write:
        OUT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        STUDY.write_text(render(report))
    if STUDY.read_text() != render(report):
        raise ValueError("outdated exercise")
    print("Verified de-identified paired reading exercise and evidence count comparison.")
