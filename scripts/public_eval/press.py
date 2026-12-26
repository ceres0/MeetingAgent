"""Structural dialogue labels from official Chinese press conference HTML.

The site repeats its body for desktop and mobile. No question, reference, label
or caller identity is recovered from cached application outputs.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import date
from html import unescape
from pathlib import Path

from scripts.public_eval.bootstrap import PUBLIC
from scripts.public_eval.collect import DOWNLOADS, sha
from scripts.public_eval.sources import DATA, Probe, Record
from scripts.public_eval.summarize import load, write

REPORTER = re.compile(r"^(?P<name>[^，。；！？:：]{1,36}记者)\s*[:：]\s*(?P<text>.*)$")
SPEAKER = re.compile(r"^(?P<name>[\u3400-\u9fff]{2,5})\s*[:：]\s*(?P<text>.*)$")
NUMBER = re.compile(r"^(\d{1,2})[.、．]\s*(.+)$")
ANSWER = re.compile(r"^答[:：]\s*(.+)$")
DATE = re.compile(r"(\d{4})/(\d\d)/(\d\d)\s+\d\d:\d\d")


def paragraphs(text):
    containers = re.split("TRS_UEDITOR|TRS_Editor", text)[1:]
    if not containers:
        raise ValueError("markup")
    blocks = [block.split("</div>")[0] for block in containers]
    if len(set(blocks)) != 1:
        raise ValueError("mobile_copy")
    body = re.sub(r"<style.*?</style>", "", blocks[0], flags=re.S)
    rows = []
    for raw in re.findall(r"<p(?:\s[^>]*)?>(.*?)</p>", body, re.S | re.I):
        line = " ".join(unescape(re.sub(r"<[^>]*>", "", raw)).split())
        if line:
            rows.append(line)
    return rows


def exchanges(rows):
    out = []
    numbered = any(ANSWER.match(p) for p in rows) and not any(REPORTER.match(p) for p in rows)
    marks = [
        (i, m) for i, p in enumerate(rows) if (m := (NUMBER if numbered else REPORTER).match(p))
    ]
    if len(marks) < 2:
        raise ValueError("missing_questions")
    for k, (start, header) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(rows)
        current = rows[start + 1 : end]
        if numbered:
            if int(header[1]) != k + 1 or not current or not (response := ANSWER.match(current[0])):
                raise ValueError("numbering")
            question = header[2]
            who = f"question-{k + 1}"
            name = "briefing"
            answer = [response[1], *current[1:]]
        else:
            who = header["name"]
            answer_start = next((j for j, p in enumerate(current) if SPEAKER.match(p)), None)
            if answer_start is None or answer_start > 6:
                raise ValueError("no_respondent")
            response = SPEAKER.match(current[answer_start])
            name = response["name"]
            question = "".join([header["text"], *current[:answer_start]])
            answer = [response["text"], *current[answer_start + 1 :]]
        answer = [line for line in answer if line]
        if not 3 <= len(question) <= 1500 or not answer or question in "".join(answer):
            raise ValueError("invalid_pair")
        out.append((who, question, name, answer))
    return out


def publication(text):
    marker = DATE.search(text)
    if not marker:
        raise ValueError("missing_publication_date")
    return date.fromisoformat("-".join(marker.groups()))


def record(path, *, with_questions=True):
    text = path.read_text(encoding="utf-8")
    day = publication(text)
    if not 2023 <= day.year <= 2026:
        raise ValueError("outside_publication_years")
    split = "train" if day.year < 2025 else "dev" if day.year == 2025 else "test"
    rows = exchanges(paragraphs(text))
    assigned = {}

    def alias(who):
        return assigned.setdefault(who, "发言人" + str(len(assigned) + 1))

    turns = []
    probes = []
    for person, q, who, parts in rows:
        speaker = alias(person)
        if with_questions:
            turns.append((speaker, q))
        first = len(turns)
        for p in parts:
            turns.append((alias(who), p))
        probes.append(Probe(q, ((first, len(turns) - 1),)))
    if not with_questions and any(p.question in line for p in probes for _, line in turns):
        raise ValueError("leaked_question")
    return Record(
        "stats", split, path.stem, day.isoformat(), turns, probes, date=day.isoformat()
    ).validate()


def short(q):
    options = re.findall(r"[^。！？!?]+[？?]", q)
    if not options:
        return None
    tail = options[-1].strip()
    if len(tail) < 8 or re.sub(r"(?:谢谢[。！!]?)?$", "", q.strip()).strip() == tail:
        return None
    return tail


def check(files):
    days = set()
    accepted = []
    skipped = []
    counts = {k: Counter() for k in ("train", "dev", "test")}
    signature = hashlib.sha256()
    for row in files:
        p = DATA / row["path"]
        if p.parent != DATA / "stats" or sha(p) != row["sha256"]:
            raise ValueError("content drift")
        try:
            a = record(p)
            b = record(p, with_questions=False)
        except ValueError as exc:
            skipped.append({"path": row["path"], "reason": str(exc)})
            continue
        if a.date in days:
            raise ValueError("duplicate meeting")
        days.add(a.date)
        assert len(a.queries) == len(b.queries)
        signature.update(
            json.dumps(
                [
                    a.uid,
                    a.date,
                    a.turns,
                    [q.spans for q in a.queries],
                    b.turns,
                    [q.spans for q in b.queries],
                ],
                ensure_ascii=False,
            ).encode()
        )
        counts[a.split].update(
            records=1,
            turns=len(a.turns),
            queries=len(a.queries),
            shorter=sum(bool(short(q.question)) for q in a.queries),
        )
        accepted.append(row | {"date": a.date, "split": a.split})
    return {
        "counts": counts,
        "files": accepted,
        "omitted": skipped,
        "signature": signature.hexdigest(),
    }


def meetings(split, *, with_questions=True):
    for row in load(PUBLIC / "press.json")["files"]:
        if row["split"] != split:
            continue
        file = DATA / row["path"]
        if sha(file) != row["sha256"]:
            raise ValueError("source drift")
        yield record(file, with_questions=with_questions)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    manifest = check(load(DOWNLOADS / "stats-series.json")["files"])
    print(manifest["counts"], manifest["omitted"])
    if args.out:
        write(args.out, manifest)
