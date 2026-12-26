"""Separate speaker titles in additional public Traditional Chinese exchanges."""

import re
from html import unescape

from scripts.public_eval.field_archive import pinned
from scripts.public_eval.sources import Probe, Record

_ROLE = re.compile(
    r"^(記者|局長|[一-鿿]{1,20}(?:司長|局長|署長|處長|總監|主任|專員|秘書長|主席|總裁))(?:（[^）]{1,24}）)?[：:]\s*(.*)$"
)
_BODY = re.compile(r'<span\s+id="pressrelease"[^>]*>(.*?)(?=<div\b|</span>)', re.S)


def parse(path, split):
    mark = _BODY.search(path.read_text(encoding="utf-8-sig"))
    if not mark:
        raise ValueError("markup")
    blocks = []
    for row in re.split(r"<br\s*/?>", mark[1], flags=re.I):
        text = " ".join(unescape(re.sub("<[^>]+>", "", row)).replace("\u200b", "").split())
        if not text or text.startswith(("（請", "（完", "（另", "（英文")):
            continue
        if head := _ROLE.match(text):
            blocks.append((head[1], []))
            text = head[2]
        elif (
            blocks
            and re.match(r"^.{2,9}：", text)
            and not re.match(r"^第[一二三四五六七八九]個原因：", text)
        ):
            raise ValueError("unrecognized_header")
        if text and blocks:
            blocks[-1][1].append(text)
    pairs = []
    aliases = {}
    offices = {name for name, _ in blocks if name.endswith("局長") and name != "局長"}
    for name, entries in blocks:
        if name == "局長" and len(offices) == 1:
            name = next(iter(offices))
        if name == "記者":
            question = "".join(entries)
            if not 3 <= len(question) <= 1500:
                raise ValueError("invalid_question")
            pairs.append((question, []))
        elif pairs:
            code = aliases.setdefault(name, "發言人" + str(len(aliases) + 1))
            pairs[-1][1].extend((code, t) for t in entries)
    if not pairs or any(not a for _, a in pairs):
        raise ValueError("missing_reply")
    turns = []
    queries = []
    for q, a in pairs:
        start = len(turns)
        turns.extend(a)
        queries.append(Probe(q, ((start, len(turns) - 1),)))
    if any(q.question in text for q in queries for _, text in turns):
        raise ValueError("leak")
    d = path.stem[1:9]
    return Record(
        "media", split, path.stem, d, turns, queries, date=f"{d[:4]}-{d[4:6]}-{d[6:]}"
    ).validate()


def read(split):
    records = []
    skip = []
    for _, p in pinned("media", split):
        try:
            records.append(parse(p, split))
        except ValueError as exc:
            skip.append([p.stem, str(exc)])
    if len({r.text_hash for r in records}) != len(records):
        raise ValueError("duplicate transcripts")
    return records, skip
