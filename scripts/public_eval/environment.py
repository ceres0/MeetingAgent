"""Independent meeting-question set. Parse the marked press transcript body only."""

import argparse
import hashlib
import json
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from scripts.public_eval.bootstrap import PUBLIC
from scripts.public_eval.collect import DOWNLOADS, sha
from scripts.public_eval.sources import DATA, Probe, Record
from scripts.public_eval.summarize import load, write

_SPEAKER = re.compile(r"^([^:：。，！？；]{2,40})\s*[:：]\s*(.*)$")
_MEDIA = re.compile(
    r"(?:记者|新闻|报道|央视|都市报|日报|青年报|时报|周末|频道|社|周刊|电视台|广播|客户端|报|网)$"
)


class Body(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.lines = []
        self.pending = []
        self.strong = False
        self.skip = False

    def flush(self):
        line = " ".join("".join(self.pending).split())
        if line:
            self.lines.append((line, self.strong))
        self.pending = []
        self.strong = False

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (self.depth or "TRS_Editor" in (dict(attrs).get("class") or "")):
            self.depth += 1
        if not self.depth:
            return
        if tag in {"div", "p", "br"}:
            self.flush()
        if tag in {"style", "script"}:
            self.skip = True
        if tag in {"b", "strong"} and len("".join(self.pending).strip()) < 8:
            self.strong = True

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag in {"div", "p"}:
            self.flush()
        if tag in {"style", "script"}:
            self.skip = False
        if tag == "div":
            self.depth -= 1

    def handle_data(self, text):
        if self.depth and not self.skip:
            self.pending.append(text)


def pairs(lines):
    questions = []
    for i, (line, _) in enumerate(lines):
        m = _SPEAKER.match(line)
        if m and _MEDIA.search(m[1].strip()):
            questions.append(i)
    if len(questions) < 3:
        raise ValueError("missing_interviewer_headings")
    for n, start in enumerate(questions):
        end = questions[n + 1] if n + 1 < len(questions) else len(lines)
        q = _SPEAKER.match(lines[start][0])[2]
        a = []
        speaker = None
        for line, strong in lines[start + 1 : end]:
            m = _SPEAKER.match(line)
            if m and len(m[1]) <= 4 and (strong or speaker is None):
                speaker = m[1].strip()
                line = m[2].strip()
            if not speaker:
                if not (strong and len(line) < 22):
                    q += line
            elif line and not (strong and len(line) < 22 and not re.search("[。！？，]", line)):
                a.append((speaker, line))
        if not a or not 5 <= len(q) <= 1500:
            raise ValueError("incomplete_question_response")
        yield q, a


def parse(path):
    raw = path.read_text(encoding="utf-8")
    tag = re.search(r'<meta name="PubDate" content="(\d{4}-\d\d-\d\d)', raw)
    if not tag:
        raise ValueError("missing_date")
    day = tag[1]
    body = Body()
    body.feed(raw)
    turns = []
    queries = []
    roster = {}
    for question, answers in pairs(body.lines):
        first = len(turns)
        for talker, line in answers:
            code = roster.setdefault(talker, "发言人" + str(len(roster) + 1))
            turns.append((code, line))
        queries.append(Probe(question, ((first, len(turns) - 1),)))
    if any(q.question in text for q in queries for _, text in turns):
        raise ValueError("question_leaked")
    return Record("environment", "external", path.stem, day, turns, queries, date=day).validate()


def check(files):
    series = []
    omission = []
    counts = Counter()
    groups = set()
    signature = hashlib.sha256()
    for item in files:
        path = DATA / item["path"]
        if path.parent != DATA / "environment" or sha(path) != item["sha256"]:
            raise ValueError("source drift")
        try:
            r = parse(path)
        except ValueError as exc:
            omission.append({"path": item["path"], "error": str(exc)})
            continue
        if r.date in groups:
            raise ValueError("duplicate record date")
        groups.add(r.date)
        signature.update(
            json.dumps(
                [r.uid, r.date, r.turns, [[q.question, q.spans] for q in r.queries]],
                ensure_ascii=False,
            ).encode()
        )
        counts.update(records=1, queries=len(r.queries), turns=len(r.turns))
        series.append(item)
    return {
        "files": series,
        "signature": signature.hexdigest(),
        "counts": dict(counts),
        "skipped": omission,
    }


def meetings():
    for row in load(PUBLIC / "environment.json")["files"]:
        path = DATA / row["path"]
        if sha(path) != row["sha256"]:
            raise ValueError("source changed")
        yield parse(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    meta = check(load(DOWNLOADS / "environment-list.json")["files"])
    print(meta["counts"], meta["skipped"])
    if args.out:
        write(args.out, meta)
