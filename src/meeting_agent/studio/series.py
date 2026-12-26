"""Suggest boundaries for a collection of minutes while preserving every source line."""

import hashlib
import re
from dataclasses import dataclass
from datetime import date

from meeting_agent.studio.sources import SourceError

MAX_SESSIONS = 120
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_ISO = re.compile(
    r"(?<!\d)((?:19|20)\d{2})\s*(年|[-./])\s*(\d{1,2})\s*(月|--?|[./])\s*(\d{1,2})(?:\s*[日号])?(?!\d|[.]\d)"
)
_MD = re.compile(r"^(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_US = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2})(?:st|rd|nd|th)?(?:,?\s+((?:19|20)\d{2}))?\b",
    re.I,
)
_MEETING = re.compile(
    r"(?:会议纪要|会议记录|例会|会议小结|周会|月会|评审会|研讨会|会议议题|公开会议|会议纪錄|議事錄|會議紀要|组会|复盘会|會議記錄|沟通会|例會|\b(?:meeting(?: minutes| notes)?|minutes of (?:the )?\w+|standup|retrospective|sync[- ]?up)\b)",
    re.I,
)
_GENERIC = re.compile(
    r"^(?:会议纪要|会议记录|会议议题|meeting minutes|meeting notes|minutes)[：:\s]*$", re.I
)
_META = re.compile(
    r"^(?:时间|日期|会议日期|会议时间|date|time|when)(?: and time)?(?:$|\s*[:：])", re.I
)
_EVENT = re.compile(
    r"^(?:至今|前|之后|以前|之前|后|至|起|完成|截止|发布版本|开始|计划|上会|到|已|需要|延至|下次|[，,、]|[–~－至—]\s*\d)|上会汇报过|已经|提交截止|deadline|due by",
    re.I,
)
_NOTICE = re.compile(
    r"(?:(?:会议|例会|周会)(?:决定)?(?:取消|顺延|延期)|取消(?:本次|本周|本期)?(?:会议|例会|周会)|(?:meeting|session) (?:has been |is |was )?(?:cancelled|canceled|postponed))",
    re.I,
)
_HOST = re.compile(r"^(?:轮值主持人?|轮值主席|主持人|召集人|chair|facilitator)\s*[:：]", re.I)
_HEADING = re.compile(r"^(#{1,4})\s+")


@dataclass(frozen=True)
class Header:
    line: int
    title: str
    day: str | None
    reason: str
    caution: bool = False


def clean(s):
    return _HEADING.sub("", s.strip().lstrip("\ufeff")).strip(" \t*_\x60#")


def day(year, month, number):
    try:
        return date(int(year), int(month), int(number)).isoformat()
    except (ValueError, TypeError):
        return None


def stamped(m):
    if (m[2], m[4]) not in {("年", "月"), ("/", "/"), (".", "."), ("-", "-"), ("-", "--")}:
        return None
    return day(m[1], m[3], m[5])


def metadata_date(title, after):
    for i, line in enumerate(after):
        if not _META.match(line):
            continue
        for item in after[i : i + 2]:
            if hit := _ISO.search(item):
                return stamped(hit), True
            if hit := _US.search(item):
                year = hit[3]
                if not year and (source := re.search(r"\b(?:19|20)\d{2}\b", title)):
                    year = source[0]
                return day(year, _MONTHS.index(hit[1].lower()) + 1, hit[2]), True
    return None, False


def headers(lines):
    titles = [clean(s) for s in lines]
    recurring = sum(bool(_HOST.match(t)) for t in titles)
    found = []
    for i, title in enumerate(titles):
        if not 1 <= len(title) <= 180:
            continue
        number = i + 1
        mark = _HEADING.match(lines[i].lstrip())
        previous = next((s for s in reversed(titles[max(0, i - 3) : i]) if s), "")
        if recurring >= 3 and _HOST.match(title) and re.fullmatch(r"[-─=]{6,}", previous):
            found.append(Header(number, "未注明日期的会议", None, "roster", True))
            continue
        hit = _ISO.match(title)
        partial = _MD.match(title)
        if hit or partial:
            rest = title[(hit or partial).end() :].strip()
            if _META.match(previous) or _EVENT.search(rest):
                continue
            date_label = stamped(hit) if hit else None
            strong = _MEETING.search(rest) or re.search(
                r"会议(?:[：:\s（(]|$)|评审$|议题申报|(?:专题|技术|工程|产品|进展|能力|系统).{0,20}(?:介绍|交流|分享|报告)",
                rest,
            )
            if strong or (hit and not rest.strip("：:")):
                reason = "date_title" if strong else "bare"
                if not strong and hit[2] == ".":
                    continue
                if rest.endswith(("。", "；", ";")) and not mark:
                    continue
                if not strong and _ISO.match(previous):
                    continue
                caution = not date_label or bool(hit and hit[4] == "--")
                label = title if strong else (date_label or title) + " · 会议记录"
                found.append(Header(number, label, date_label, reason, caution))
                continue
        if not _MEETING.search(title) or not mark:
            continue
        inside = _ISO.search(title)
        if inside:
            found.append(Header(number, title, stamped(inside), "date_title", not stamped(inside)))
        else:
            value, field = metadata_date(title, [t for t in titles[i + 1 : i + 8] if t][:4])
            if field or (len(mark[1]) == 1 and not _GENERIC.match(title)):
                found.append(
                    Header(number, title, value, "metadata" if field else "heading", not value)
                )
    # A collection header is not an extra session. Keep it in the first
    # body if a pair of subordinate dated meeting titles establishes a series.
    if (
        len(found) >= 3
        and found[0].reason == "heading"
        and found[1].line <= 10
        and all(h.day for h in found[1:3])
    ):
        levels = [_HEADING.match(lines[h.line - 1].lstrip()) for h in found[:3]]
        if all(levels) and all(len(item[1]) > len(levels[0][1]) for item in levels[1:]):
            found = found[1:]
    return found


def sections(content, cuts=None):
    """Return reproducible, 1-based, inclusive line ranges and review hints."""
    lines = content.splitlines(keepends=True)
    if not lines or not content.strip() or "\x00" in content:
        raise SourceError("invalid_text")
    if len(lines) > 40000:
        raise SourceError("collection_size")
    result = headers(lines)
    detected = {v.line: v for v in result}
    first = result[0] if result and result[0].line <= 10 else None
    limited = False
    if cuts is None:
        cuts = [h.line for h in result if h != first and h.line != 1] if len(result) > 1 else []
        if len(cuts) >= MAX_SESSIONS:
            limited = True
            cuts = []
    if (
        not isinstance(cuts, list)
        or len(cuts) >= MAX_SESSIONS
        or not all(type(c) is int and 1 < c <= len(lines) for c in cuts)
        or cuts != sorted(set(cuts))
    ):
        raise SourceError("collection_cuts")
    output = []
    seen = {}
    days = {}
    starts = [1, *cuts, len(lines) + 1]
    for begin, stop in zip(starts, starts[1:], strict=False):
        body = lines[begin - 1 : stop - 1]
        if not any(s.strip() for s in body):
            raise SourceError("collection_empty", cue=begin)
        header = first if begin == 1 and first and first.line < stop else detected.get(begin)
        flags = []
        if header is None:
            n = next(j for j, t in enumerate(body, begin) if t.strip())
            name = clean(lines[n - 1])
            if _HOST.match(name) or re.search(r"@|https?:|密码|passcode|会议号", name, re.I):
                name = ""
            header = Header(
                n,
                name[:120] or f"会议记录 · 第 {n} 行",
                None,
                "manual" if begin > 1 else "preamble",
                True,
            )
        if header.caution or not header.day:
            flags.append("verify_date")
        if len(body) <= 12 and _NOTICE.search("".join(body)):
            flags.append("notice")
        data = {
            "first": begin,
            "last": stop - 1,
            "heading": header.line,
            "title": header.title,
            "meeting_date": header.day,
            "reason": header.reason,
            "flags": flags,
        }
        if header.day is not None:
            # A repeated date may describe another session. Do not merge on date alone.
            normalized = re.sub(
                r"[\W_]+", "", "".join(line for line in body if not line.lstrip().startswith("#"))
            ).casefold()
            key = header.day, hashlib.sha256(normalized.encode()).hexdigest()
            if len(normalized) >= 80 and key in seen:
                flags.append("possible_duplicate")
                data["repeat_of"] = seen[key]
            elif header.day in days:
                flags.append("same_day")
            seen.setdefault(key, begin)
            days[header.day] = begin
        output.append(data)
    return {"sessions": output, "line_count": len(lines), "limited": limited}
