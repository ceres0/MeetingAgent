"""Validate the data-only Word import contract and map visible spans to physical positions."""

import re
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from meeting_agent.schemas import StrictModel, TranscriptSegment
from meeting_agent.studio.word_pairs import columns
from meeting_agent.studio.word_sections import MAX_PAIRS, suggestions
from meeting_agent.studio.word_worker import MAX_BLOCKS, MAX_CELLS, MAX_SLOTS, MAX_TEXT

Number = Annotated[int, Field(strict=True, ge=1, le=MAX_BLOCKS)]
WarningCode = Literal[
    "links",
    "visuals",
    "other",
    "hidden",
    "fields",
    "numbering",
    "revisions",
    "merged",
    "short_link",
]


class Paragraph(StrictModel):
    paragraph: Number
    role: Literal["heading", "list"] | None = None
    text: str = Field(min_length=1, max_length=MAX_TEXT)


class Row(StrictModel):
    table: Number
    row: Number
    cells: list[str] = Field(min_length=1, max_length=MAX_CELLS)


class Candidate(StrictModel):
    prompt: Number
    first: Number
    last: Number


class WordText(StrictModel):
    blocks: list[Paragraph | Row] = Field(min_length=1, max_length=MAX_SLOTS)
    merged_tables: list[Number] = Field(default_factory=list, max_length=MAX_BLOCKS)
    warnings: list[WarningCode] = Field(default_factory=list, max_length=10)
    timed_headings: StrictBool = False
    candidates: list[Candidate] = Field(default_factory=list, max_length=MAX_PAIRS)
    selected: list[Number] = Field(default_factory=list, max_length=MAX_PAIRS)

    @model_validator(mode="after")
    def order(self):
        if (
            len(set(self.warnings)) != len(self.warnings)
            or sorted(set(self.merged_tables)) != self.merged_tables
        ):
            raise ValueError("duplicate word attributes")
        para = table = row = size = slots = 0
        inside = has_text = False
        for item in self.blocks:
            if isinstance(item, Paragraph):
                if item.paragraph <= para:
                    raise ValueError("paragraph order")
                inside = False
                para = item.paragraph
                values = [item.text]
            else:
                if item.table < table or (item.table == table and (not inside or item.row <= row)):
                    raise ValueError("table order")
                inside = True
                table, row = item.table, item.row
                values = item.cells
            if not any(values) or any("\x00" in v for v in values):
                raise ValueError("empty block or null")
            has_text = has_text or any(c.isalnum() for v in values for c in v)
            for v in values:
                if v:
                    size += len(v) + 1
                    slots += 1
        if self.candidates or self.selected:
            expected = suggestions(self.blocks)
            if self.candidates and [s.model_dump() for s in self.candidates] != expected:
                raise ValueError("unexpected section suggestions")
            if self.selected and (
                self.timed_headings
                or sorted(set(self.selected)) != self.selected
                or not set(self.selected) <= {s["prompt"] for s in expected}
            ):
                raise ValueError("invalid heading selection")
        if not has_text or size > MAX_TEXT + 1 or slots > MAX_SLOTS:
            raise ValueError("missing or excessive text")
        return self

    def values(self):
        for block in self.blocks:
            if isinstance(block, Paragraph):
                yield block.text, {"paragraph": block.paragraph}
            else:
                for index, value in enumerate(block.cells, 1):
                    if value:
                        yield value, {"table": block.table, "row": block.row, "cell": index}


# An opt-in convention for transcript exports. Never infer times in the default
# minutes mode or within table cells. Match only one heading at a paragraph start.
_HEADER = re.compile(
    r"(?P<person>[\w·@][\w .·'’@-]{0,47}?)(?:[ \t\xa0]+|[ \t]*[（(\[【])"
    r"(?P<stamp>(?:\d{1,3}:)?\d{1,2}:[0-5]\d(?:[.,]\d{1,3})?)"
    r"(?:[)）\]】])?(?:[ \t]*[:：][ \t]*|[ \t]+|(?=\n|$))"
)
_FIELD = re.compile(
    r"(?i)会议时间|日期|时间|时长|会议日期|time|duration|date|meeting|recording|agenda|chapter|start|end|transcript"
)


class HeadingsError(ValueError):
    pass


def _header(text):
    match = _HEADER.match(text)
    if not match:
        return None
    speaker = match["person"].strip()
    pieces = match["stamp"].replace(",", ".").split(":")
    if not any(c.isalpha() for c in speaker) or _FIELD.fullmatch(speaker):
        return None
    if len(pieces) == 3 and int(pieces[1]) > 59:
        return None
    seconds = 0.0
    for value in pieces:
        seconds = seconds * 60 + float(value)
    return speaker, seconds, match.end()


def layout(packet: WordText):
    segments = []
    text = []
    positions = []
    heading = None
    offset = count = 0
    last = None
    waiting = False
    for value, location in packet.values():
        if "table" in location:
            if waiting:
                raise HeadingsError()
            heading = None
        elif packet.timed_headings:
            if match := _header(value):
                name, stamp, trim = match
                if waiting or (last is not None and stamp < last):
                    raise HeadingsError()
                last = stamp
                count += 1
                heading = (name, stamp, location["paragraph"])
                location["trim"] = trim
                waiting = not value[trim:].strip()
            else:
                waiting = False
        if heading and not location.get("trim"):
            location["heading"] = heading[2]
        text.append(value)
        end = offset + len(value)
        positions.append({"start": offset, "end": end, **location})
        segments.append(
            TranscriptSegment(
                char_start=offset,
                char_end=end,
                speaker=heading[0] if heading else None,
                timestamp_start=heading[1] if heading else None,
            )
        )
        offset = end + 1
    if packet.timed_headings and (count < 2 or waiting):
        raise HeadingsError()
    rows = [v for v in packet.blocks if isinstance(v, Row)]
    qa = columns(rows, set(packet.merged_tables))
    selected = set(packet.selected)
    sections = (
        [e for e in suggestions(packet.blocks) if e["prompt"] in selected] if selected else []
    )
    meta = {
        **({"qa": qa} if qa else {}),
        **({"sections": sections} if sections else {}),
        "locations": positions,
        "paragraphs": len(packet.blocks) - len(rows),
        "tables": len({r.table for r in rows}),
        "rows": len(rows),
        "cells": len(text) - len(packet.blocks) + len(rows),
        "merged_tables": packet.merged_tables,
        "warnings": sorted(packet.warnings),
        "headings": count,
    }
    return "\n".join(text), segments, meta
