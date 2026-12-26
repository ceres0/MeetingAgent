"""Newly sampled historic releases, stripped of prompts and introductory remarks."""

import re

from scripts.public_eval.field_archive import pinned
from scripts.public_eval.press import exchanges, paragraphs, publication
from scripts.public_eval.sources import Probe, Record


def parse(path):
    markup = path.read_text(encoding="utf-8")
    day = publication(markup)
    if not 2020 <= day.year <= 2022:
        raise ValueError("wrong period")
    panels = re.split("TRS_UEDITOR|TRS_Editor", markup)[1:]
    # Some older releases repeat a small credit panel *and* a long
    # body for desktop/mobile. Take only a single unique, repeated body.
    bodies = [v.split("</div>")[0] for v in panels if v.split("</div>")[0].count("<p") >= 6]
    if not bodies or len(set(bodies)) != 1:
        raise ValueError("ambiguous_body")
    blocks = paragraphs("TRS_Editor" + bodies[0] + "</div>")
    turns = []
    queries = []
    for _speaker, q, _person, answers in exchanges(blocks):
        first = len(turns)
        turns.extend(("发言人", s) for s in answers)
        queries.append(Probe(q, ((first, len(turns) - 1),)))
    if any(q.question in line for q in queries for _, line in turns):
        raise ValueError("question_leak")
    return Record(
        "history", "test", path.stem, day.isoformat(), turns, queries, date=day.isoformat()
    ).validate()


def read():
    records = []
    skipped = []
    for _, p in pinned("history"):
        try:
            records.append(parse(p))
        except ValueError as exc:
            skipped.append([p.stem, str(exc)])
    if len({d.text_hash for d in records}) != len(records) or len({d.date for d in records}) != len(
        records
    ):
        raise ValueError("duplicate archive")
    return records, skipped
