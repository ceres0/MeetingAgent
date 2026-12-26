"""Conservative calendar normalization; source text remains verbatim.

Yearless month/day expressions use the meeting's year, never the next future
occurrence. January/December adjacency is left unresolved because the year may
cross the boundary. Explicit years and anchored relative dates can cross years.
This derives a calendar date, not a clock time or a commitment's factual support.
"""

import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DIGITS = {char: number for number, char in enumerate("零一二三四五六七八九")}
_DIGITS["〇"] = 0
_YEAR = r"(?:[0-9]{4}|[零〇一二三四五六七八九]{4})"
_NUMBER = r"(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3})"
_CHINESE_DATE = re.compile(rf"(?:(?P<year>{_YEAR})年)?(?P<month>{_NUMBER})月(?P<day>{_NUMBER})[日号]")
_DATE_TOKEN = re.compile(rf"[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|{_CHINESE_DATE.pattern}|(?:本|这|下)周[一二三四五六日天]|今天|明天|后天")
_PREFIX = re.compile(r"(?:(?:最晚|最迟|必须|须|需)(?:在)?|在|于|截止(?:日期|时间)?(?:为|是|到|至)?|截至)?")
_SUFFIX = re.compile(r"(?:之前|以前|之?前|为止)?(?:(?:完成|提交|交付|发送|发出|交回)[\u4e00-\u9fff]{0,24})?")
_UNCERTAIN = re.compile(r"不|没|未|非|勿|否认|拒绝|取消|撤销|待定|暂定|备选|假设|举例|可能|或|左右|大约|大概|待确认")


def _number(value: str) -> int:
    if value.isascii() and value.isdigit():
        return int(value)
    if len(value) == 1 and value in _DIGITS:
        return _DIGITS[value]
    match = re.fullmatch(r"([一二三四五六七八九]?)十([一二三四五六七八九]?)", value)
    if not match:
        raise ValueError("unsupported Chinese number")
    return (_DIGITS[match[1]] if match[1] else 1) * 10 + (_DIGITS[match[2]] if match[2] else 0)


def _anchor(meeting_date, meeting_timezone):
    if not meeting_date or not meeting_timezone:
        return None
    try:
        ZoneInfo(meeting_timezone)
        anchor = date.fromisoformat(meeting_date) if isinstance(meeting_date, str) else meeting_date
        return anchor if type(anchor) is date else None
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        return None


def _resolve_token(token, anchor):
    """Return (date, literal|meeting_year|relative); never search outside token."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", token):
        return date.fromisoformat(token), "literal"
    match = _CHINESE_DATE.fullmatch(token)
    if match:
        month, day = _number(match["month"]), _number(match["day"])
        year = match["year"]
        if year:
            year = int(year) if year.isascii() else int("".join(str(_DIGITS[char]) for char in year))
            return date(year, month, day), "literal"
        if anchor is None or (anchor.month, month) in {(12, 1), (1, 12)}:
            return None, "meeting_year"
        return date(anchor.year, month, day), "meeting_year"
    if anchor is None:
        return None, "relative"
    relative = {"今天": 0, "明天": 1, "后天": 2}
    if token in relative:
        return anchor + timedelta(days=relative[token]), "relative"
    match = re.fullmatch(r"(本|这|下)周([一二三四五六日天])", token)
    if match:
        weekday = "一二三四五六日".index(match[2].replace("天", "日"))
        return anchor + timedelta(days=weekday - anchor.weekday() + (7 if match[1] == "下" else 0)), "relative"
    return None, "relative"


def normalize_action_due_date(action: dict, meeting_date: date | str | None,
                              meeting_timezone: str | None) -> None:
    """Keep deterministic date and field derivations consistent, in place.

    Calendar calculation supplies no evidence of a commitment. In particular,
    insufficient/ambiguous/contradicted support never becomes supported here.
    """
    if not action.get("due_raw"):
        return
    support = action.get("field_support", {}).get("due_date")
    if support and support.get("origin", "").startswith("human_"):
        return
    derived = derive_due_date(action["due_raw"], meeting_date, meeting_timezone)
    action.update(derived)
    if support is not None:
        support["derivation"] = derived["due_date_derivation"]
        if derived["due_date_derivation"] is not None and derived["due_date_derivation"] != "explicit_iso_date":
            support["origin"] = "meeting_inferred"
        elif derived["due_date_derivation"] is None and support.get("origin") == "meeting_inferred":
            # Preserve origin/support authority but do not keep stale prose
            # claiming an ISO date was derived when this attempt is unresolved.
            support["derivation"] = "calendar_unresolved_v1;due_date=null"


def derive_due_date(raw: str | None, meeting_date: date | str | None,
                    meeting_timezone: str | None) -> dict:
    result = {"due_raw": raw, "due_date": None, "due_date_ambiguous": bool(raw),
              "due_date_derivation": None}
    if not raw or not isinstance(raw, str):
        return result
    if meeting_timezone is not None:
        try:
            ZoneInfo(meeting_timezone)
        except (ValueError, TypeError, ZoneInfoNotFoundError):
            return result
    try:
        explicit = date.fromisoformat(raw)
    except ValueError:
        explicit = None
    if explicit is not None:
        return {**result, "due_date": explicit.isoformat(), "due_date_ambiguous": False,
                "due_date_derivation": "explicit_iso_date"}
    # Recognition may ignore whitespace; due_raw itself and evidence matching
    # never do. Full prefix/suffix matching prevents extracting an attractive
    # date substring from alternatives, ranges, negation or unrelated prose.
    phrase = re.sub(r"\s+", "", raw).strip("。.!！；;")
    if _UNCERTAIN.search(phrase):
        return result
    tokens = list(_DATE_TOKEN.finditer(phrase))
    if not 1 <= len(tokens) <= 2 or not _PREFIX.fullmatch(phrase[:tokens[0].start()]):
        return result
    suffix = phrase[tokens[-1].end():]
    if len(tokens) == 2:
        connector = phrase[tokens[0].end():tokens[1].start()]
        if connector in {"（", "("}:
            closing = "）" if connector == "（" else ")"
            if not suffix.startswith(closing):
                return result
            suffix = suffix[1:]
        elif connector not in {"就是", "也就是", "即", "即为", "也即", "，即", ",即"}:
            return result
    if not _SUFFIX.fullmatch(suffix):
        return result
    anchor = _anchor(meeting_date, meeting_timezone)
    try:
        resolutions = [_resolve_token(token.group(), anchor) for token in tokens]
    except (ValueError, OverflowError):
        return result
    if any(value is None for value, _ in resolutions):
        return result
    resolved, kind = resolutions[0]
    if len(resolutions) == 2:
        if resolutions[1][0] != resolved or sum(kind == "relative" for _, kind in resolutions) != 1:
            return result
        policy = "calendar_redundant_date_v1"
    elif kind == "relative":
        policy = "calendar_week_monday_v1"  # Existing raw weekday derivations remain stable.
    elif kind == "meeting_year":
        policy = "meeting_year_month_day_v1"
    else:
        policy = "calendar_explicit_date_v1"
    derivation = (f"{policy};raw={raw}" if kind == "literal" and len(resolutions) == 1 else
                  f"{policy};meeting_date={anchor.isoformat()};timezone={meeting_timezone};raw={raw}")
    return {**result, "due_date": resolved.isoformat(), "due_date_ambiguous": False,
            "due_date_derivation": derivation}
