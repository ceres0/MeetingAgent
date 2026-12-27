"""Non-authoritative dates and layout fields in written minutes.

Only the derived view changes. Original source bytes, user speaker overlays and
the identity of an earlier import remain stable.
"""

import re
from collections import Counter
from datetime import date

from meeting_agent.studio.markers import layout_marker

_FIELD = re.compile(
    r"(?:(?:会议|本期|上期|当次)?(?:结论|遗留问题|遗留事项|审议结果|讨论结果|评审结果|议题|议程|地点|时间|参与人|记录人|汇报人|报告人|联络人|联系人|会议链接)|议题\s*[0-9一二三四五六七八九十]+|(?:Agenda|Conclusion|Presenter|Reporter|Outcome|Action items|Topic\s+\d+))",
    re.I,
)
_TOPIC = re.compile(
    r"(?im)^[ \t#*０-９\d一二三四五六七八九十、.]*议题(?:[（(:：0-9一二三四五六七八九十 \t]|列表|申报)|^[ \t#*]*(?:topic\s+\d+|agenda)\b"
)
_NOTES = re.compile(
    r"(?im)^[ \t#*]*(?:(?:会议(?:纪要|结论|记录)|遗留问题|评审结果|汇报人|结论)(?:\s*[:：*（(]|\s*$)|notes\b|outcome\b)"
)
_DATE = re.compile(
    r"(?<![\d.])((?:19|20)\d{2})\s*(年|[./_-])\s*(\d{1,2})\s*(月|[./_-])\s*(\d{1,2})(?!\d|[.]\d)"
)
_SHORT = re.compile(r"(?<![\d.])((?:19|20)\d{2})([01]\d)([0-3]\d)(?!\d|[.]\d)")
_LABEL = re.compile(
    r"(?i)^(?:会议时间|会议日期|开会日期|日期|日期时间|Date|Time|时间)[ \t:：]|会议纪要|会议记录|例会|评审会|周会|月会|纪要|meeting\b|minutes\b|standup\b"
)
_NON_DATE = re.compile(
    r"(?i)项目计划|预计|截止|版本号?|发布日|到期|下次|上次|请在|之前|已于|due by|version\s*[:#]|deadline|next meeting"
)


def is_minutes(text):
    return bool(
        _NOTES.search(text)
        and (_TOPIC.search(text) or re.search(r"(?m)^[ \t]*会议链接\s*[:：]\s*https?://", text))
    )


def is_field(value):
    return bool(value and _FIELD.fullmatch(value.strip()))


def written_parts(text, parts):
    return {
        i
        for i, p in enumerate(parts)
        if p.get("format") == "text" and is_minutes(text[p["start"] : p["end"]])
    }


def _valid(m):
    try:
        if len(m.groups()) == 3:
            return date(*map(int, m.groups())).isoformat()
        if (m[2], m[4]) not in {("-", "-"), ("_", "_"), ("/", "/"), (".", "."), ("年", "月")}:
            return None
        return date(int(m[1]), int(m[3]), int(m[5])).isoformat()
    except ValueError:
        return None


def _single(values):
    actual = {_valid(m) for m in values}
    return actual.pop() if len(actual) == 1 else None


def dates(name, text):
    stem = name.rsplit(".", 1)[0]
    filename = _single([*_DATE.finditer(stem), *_SHORT.finditer(stem)])
    candidates = {}
    rows = text.splitlines()
    for i, line in enumerate(rows[:12], 1):
        v = line.strip().lstrip("\ufeff#* \t").rstrip("*").strip()
        if len(v) > 200 or _NON_DATE.search(v):
            continue
        if not (_LABEL.search(v) or (_DATE.fullmatch(v) and i <= 2)):
            continue
        stamp = _single(_DATE.finditer(v))
        if stamp:
            candidates.setdefault(stamp, i)
    day = next(iter(candidates)) if len(candidates) == 1 else None
    if not day and not filename and len(candidates) < 2:
        return None
    return {
        "file_date": filename,
        "heading_date": day,
        "heading_line": candidates.get(day),
        "conflict": bool(day and filename and day != filename),
        "multiple": len(candidates) > 1,
    }


def preview_dates(source):
    if source.format not in {"text", "speaker_md"}:
        return None
    return dates(source.name, source.content)


def layout_field(raw, name):
    if not is_field(name):
        return False
    return bool(
        re.match(r"^\s*(?:\*\*)?" + re.escape(name.strip()) + r"\s*(?:\*\*)?\s*[:：、]", raw)
    )


def preview_speakers(meeting, parts):
    marked = written_parts(meeting.transcript, parts)
    names = Counter()
    part = 0
    for seg in meeting.segments:
        if not seg.speaker:
            continue
        while part + 1 < len(parts) and seg.char_start >= parts[part]["end"]:
            part += 1
        if parts[part].get("format") == "text" and layout_marker(
            meeting.transcript[seg.char_start : seg.char_end]
        ):
            continue
        if part in marked and layout_field(
            meeting.transcript[seg.char_start : seg.char_end], seg.speaker
        ):
            continue
        names.update([seg.speaker])
    return dict(names)
