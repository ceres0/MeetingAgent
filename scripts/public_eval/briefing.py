"""Read published Q&A headings, without keeping names, questions or opening speeches in input."""

import re
from html.parser import HTMLParser

from scripts.public_eval.field_archive import pinned
from scripts.public_eval.sources import Probe, Record


class Transcript(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.lines = []
        self.current = []
        self.bold = False

    def flush(self):
        text = " ".join("".join(self.current).split())
        if text:
            self.lines.append((self.bold, text))
        self.current = []
        self.bold = False

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (self.depth or "TRS_Editor" in (dict(attrs).get("class") or "")):
            self.depth += 1
        if self.depth:
            if tag in {"p", "br", "div"}:
                self.flush()
            if tag in {"b", "strong"} and not "".join(self.current).strip():
                self.bold = True

    def handle_data(self, text):
        if self.depth:
            self.current.append(text)

    def handle_endtag(self, tag):
        if self.depth and tag in {"p", "div"}:
            self.flush()
            if tag == "div":
                self.depth -= 1


HEADING = re.compile(r"^([^：:，。！？；]{2,48})[：:]\s*(.*)$")
MEDIA = re.compile(r"记者|新闻社$|新闻$|彭博社$|卫视$|电视台$|广播$|报$|媒体$")


def pairs(lines):
    # This archive has one presiding spokesperson. Repeated headings can
    # indicate continuations. Never put a reporter heading in an answer.
    paragraphs = []
    for bold, body in lines:
        mark = HEADING.match(body)
        if mark and (bold or MEDIA.search(mark[1])):
            paragraphs.append((mark[1].strip(), []))
            body = mark[2]
        elif bold and len(body) < 45:
            raise ValueError("heading")
        if paragraphs and body:
            paragraphs[-1][1].append(body)
    if not paragraphs or MEDIA.search(paragraphs[0][0]):
        raise ValueError("unrecognized_host")
    host = paragraphs[0][0]
    if not re.fullmatch(r"[一-鿿]{2,5}", host):
        raise ValueError("host")
    pairs = []
    for name, entries in paragraphs:
        if name == host:
            if pairs:
                pairs[-1][1].extend(entries)
        elif MEDIA.search(name):
            question = "".join(entries)
            if not 3 <= len(question) <= 1500:
                raise ValueError("question_length")
            pairs.append((question, []))
        else:
            raise ValueError("unknown_role")
    if (
        pairs
        and len(pairs[-1][1]) > 1
        and re.match(
            r"^(?:谢谢大家[，。！]*)?(?:今天的?|本场|本次)?(?:新闻)?发布会(?:就)?到此结束",
            pairs[-1][1][-1],
        )
    ):
        pairs[-1][1].pop()
    if len(pairs) < 3 or any(not response for _, response in pairs):
        raise ValueError("missing_response")
    return pairs


def parse(path, split):
    reader = Transcript()
    reader.feed(path.read_bytes().decode("gb18030"))
    turns = []
    questions = []
    for q, paragraphs in pairs(reader.lines):
        start = len(turns)
        turns.extend(("发言人", text) for text in paragraphs)
        questions.append(Probe(q, ((start, len(turns) - 1),)))
    if any(q.question in t for q in questions for _, t in turns):
        raise ValueError("question_in_response")
    day = path.stem[1:9]
    date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    return Record("briefing", split, path.stem, day, turns, questions, date=date).validate()


def read(split):
    data = []
    seen = set()
    excluded = []
    for _, p in pinned("briefing", split):
        try:
            record = parse(p, split)
        except ValueError as e:
            excluded.append([p.stem, str(e)])
            continue
        if record.text_hash in seen:
            raise ValueError("duplicate")
        data.append(record)
        seen.add(record.text_hash)
    return data, excluded
