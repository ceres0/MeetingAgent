"""Explicit heading-based Markdown transcripts, with immutable line numbers and local context."""

import re
from collections import Counter

from meeting_agent.schemas import TranscriptSegment
from meeting_agent.studio.speaker_headings import printed_heading

_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_TITLE = re.compile(r"^[ \t]{0,3}#[ \t]+(.{1,200})$")
_HEADER = re.compile(r"^[ \t]{0,3}(#{1,6})(?:[ \t]|$)")
_INDENT = re.compile(r"^(?:    |\t)")
_BULLET = re.compile(r"^[ \t]+(?:[*+-]|\d{1,4}[.)])[ \t]+(?=\S)")
_DECISION_FIELD = re.compile(r"(?i)决议|決議|decisions?|resolutions?")
_RULE = re.compile(r"^([*\-_])(?:[ \t]*\1){2,}[ \t]*$")
_DOCUMENT_FIELD = re.compile(
    r"(?i)(?:日期|时间|時間|议程|議程|主题|主題|地点|地點|出席|记录|紀錄|决议|決議|行动|行動|"
    r"行动项|行动清单|議題|议题|风险|風險|结论|結論|待办|待辦|纪要|簡報|摘要|备注|備註|"
    r"next steps|decisions?|actions?|action items?|tasks?|attendees|agenda|topic|title|"
    r"present|time|date|notes?|attendees|summary|conclusions?|link|location|minutes|risks?|todo)"
)
MAX_LINES = 10000


class LayoutError(ValueError):
    pass


def _name(value):
    label = printed_heading(value)
    if (
        not label
        or _DOCUMENT_FIELD.fullmatch(label)
        or re.search(r"https?://|www\.|[<>/:：\[\]]", label, re.I)
    ):
        return None
    return label


def inspect(text):
    # Keep numeric offsets, never write a duplicate of the name in the layout.
    offset = 0
    counts = Counter()
    headings = Counter()
    speaker = previous = title = decision = None
    fence = ""
    segments = []
    lines = []
    for index, raw in enumerate(text.splitlines(keepends=True), 1):
        value = raw.rstrip("\r\n")
        start = offset
        offset += len(raw)
        end = start + len(value)
        if not value.strip():
            continue
        if len(lines) >= MAX_LINES:
            raise LayoutError("too_many_turns")
        entry = {"line": index, "start": start, "end": end}
        if fence:
            kind = "code"
            stripped = value.strip()
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = ""
        elif opening := _FENCE.match(value):
            fence = opening[1]
            kind = "code"
            speaker = previous = decision = None
        elif (
            value.lstrip().startswith(">")
            or (_INDENT.match(value) and not _BULLET.match(value))
            or _RULE.fullmatch(value)
        ):
            kind = "aside"
        elif h := _HEADER.match(value):
            speaker = previous = decision = None
            kind = "section"
            if _DECISION_FIELD.fullmatch(printed_heading(value) or ""):
                decision = index
            elif len(h[1]) == 3 and (name := _name(value)):
                kind = "label"
                speaker = name
                previous = index
                headings[name] += 1
            elif title is None and not lines and (m := _TITLE.fullmatch(value)):
                title = m[1].strip() or None
        else:
            kind = "speech"
            if speaker:
                entry["heading"] = previous
                counts["bound"] += 1
            elif decision:
                counts["decision"] += 1
                entry["decision_line"] = decision
        counts[kind] += 1
        entry["kind"] = kind
        lines.append(entry)
        segments.append(
            TranscriptSegment(
                char_start=start, char_end=end, speaker=speaker if kind == "speech" else None
            )
        )
    metadata = {
        "positions": lines,
        "labels": counts["label"],
        "bound": counts["bound"],
        "unbound": counts["speech"] - counts["bound"] - counts["decision"],
        "decision_lines": counts["decision"],
        "asides": counts["aside"],
        "code": counts["code"],
        "sections": counts["section"],
        "distinct": len(headings),
    }
    return segments, metadata, title


def parse(text):
    segments, meta, title = inspect(text)
    if meta["labels"] < 2 or not meta["bound"]:
        raise LayoutError("invalid_speaker_md")
    return segments, meta, title


def hint(text):
    if text.count("###") < 4:
        return None
    try:
        _, meta, _ = inspect(text)
    except LayoutError:
        return None
    if meta["labels"] < 4 or not 2 <= meta["distinct"] < meta["labels"] or meta["bound"] < 3:
        return None
    return {k: v for k, v in meta.items() if k != "positions"}
