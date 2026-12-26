"""Traditional Chinese public press exchanges without using the prompts as context."""

import re
from html import unescape

from scripts.public_eval.field_archive import pinned
from scripts.public_eval.sources import Probe, Record

HEADER = re.compile(r"^(?P<role>記者|行政長官)(?:（[^）]{1,28}）)?[：:]\s*(?P<text>.*)$")


ACTING = re.compile(HEADER.pattern.replace("行政長官", "(?:署理)?行政長官"))


def exchanges(markup, *, supplement=False):
    section = re.search(r'<span\s+id="pressrelease"[^>]*>(.*?)(?=<div\b|</span>)', markup, re.S)
    if not section:
        raise ValueError("unrecognized_content")
    blocks = []
    for s in re.split(r"<br\s*/?>", section[1], flags=re.I):
        text = " ".join(unescape(re.sub("<[^>]+>", "", s)).replace("\u200b", "").split())
        if not text or text.startswith(("（請", "（完", "（另", "（英文")):
            continue
        if m := (ACTING if supplement else HEADER).match(text):
            blocks.append((m["role"], []))
            text = m["text"]
        elif re.match(r"^[^：，。！？]{2,16}：", text) and blocks:
            if not supplement or any(role == "記者" for role, _ in blocks):
                raise ValueError("unknown_role")
        if blocks and text:
            blocks[-1][1].append(text)
    responses = []
    for role, body in blocks:
        if role == "記者":
            if not 3 <= len("".join(body)) <= 1500:
                raise ValueError("question_size")
            responses.append(("".join(body), []))
        elif responses:
            responses[-1][1].extend(body)
    if not responses or any(not body for _, body in responses):
        raise ValueError("incomplete_exchange")
    return responses


def parse(path, split, *, supplement=False):
    date = path.stem[1:9]
    turns = []
    queries = []
    for q, answer in exchanges(path.read_text(encoding="utf-8-sig"), supplement=supplement):
        start = len(turns)
        turns.extend(("發言人", v) for v in answer)
        queries.append(Probe(q, ((start, len(turns) - 1),)))
    if any(q.question in line for q in queries for _, line in turns):
        raise ValueError("question_in_response")
    return Record(
        "hk", split, path.stem, date, turns, queries, date=f"{date[:4]}-{date[4:6]}-{date[6:]}"
    ).validate()


def read(split):
    ds = []
    skip = []
    seen = set()
    for _, p in pinned("hk", split):
        try:
            d = parse(p, split)
        except ValueError as e:
            skip.append([p.stem, str(e)])
            continue
        if d.text_hash in seen:
            raise ValueError("duplicate")
        ds.append(d)
        seen.add(d.text_hash)
    return ds, skip


def additional(fresh):
    data = []
    skipped = []
    for _, path in pinned("hk2" if fresh else "hk"):
        if not fresh:
            try:
                parse(path, "test")
            except ValueError:
                pass
            else:
                continue
        try:
            data.append(parse(path, "test", supplement=True))
        except ValueError as err:
            skipped.append([path.stem, str(err)])
    return data, skipped
