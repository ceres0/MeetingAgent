"""Locate explicit quantities and calendar dates without changing a value, unit or sign."""

import re
from datetime import date

# A bare count, issue id, year or month is intentionally too ambiguous.
_DIMENSIONS = """
人次 户次 趟次 公顷 公里 千米 平方公里 平方米 吨 亩 人民币 港元 美元 欧元 港币 英镑 日元 元
名 人 户 份 家 例 辆 台 笔 件 项 个 次 套 间 条
""".split()
_SCALES = "万亿 萬億 亿 億 万 萬 千 百".split()
_OTHERS = """
个月 個月 周 週 天 小时 小時 分钟 分鐘 毫秒 秒 个百分点 個百分點 百分点 百分點 基点 基點
千克 公斤 毫克 克 毫升 升 米 厘米 毫米
""".split()
_EN = r"(?:people|persons?|attendees?|participants?|employees?|users?|units?|copies|seconds?|minutes?|hours?|days?|weeks?|months?|percentage[ \t]+points?|dollars?|USD|CNY|HKD|EUR|kilometers?|kg|km|millions?|billions?|GB|MB|KB|ms)"
_CURRENCY = r"(?:US\$|HK\$|USD|CNY|HKD|EUR|GBP|[$¥€£])"
_NUMBER = r"(?:\d{1,3}(?:[ ,]\d{3})+|\d+)(?:\.\d+)?"
_SPACE = r"[ \t]*"


def _terms(values):
    return "(?:" + "|".join(sorted(values, key=len, reverse=True)) + ")"


_SUFFIX = rf"(?:{_terms(_OTHERS)}|{_terms(_SCALES)}?{_terms(_DIMENSIONS)}|(?:(?:million|billion)[ \t]+)?{_EN}(?![a-z]))"
_AMOUNT = re.compile(
    rf"(?<![A-Za-z0-9#.+-])(?<!\d,)(?P<sign>[+−-]?)(?P<prefix>{_CURRENCY}{_SPACE})?(?P<num>{_NUMBER})"
    rf"(?:(?P<unit>{_SPACE}{_SUFFIX})|(?![a-zA-Z0-9]))",
    re.I,
)
_DATE = re.compile(
    r"(?<![a-zA-Z0-9.#])(?:(?P<y>(?:19|20)\d\d)[ \t]*(?P<sep>年|[-/])[ \t]*)?"
    r"(?P<m>0?[1-9]|1[012])[ \t]*(?P<mid>月|[-/])[ \t]*(?P<d>0?[1-9]|[12]\d|3[01])(?:(?P<end>[ \t]*[日号號])|(?!\d))"
)
_ORDINAL = re.compile(r"(?:第|版本|编号|序号|议题|议程|议案|[A-Za-z]+[-_]|\d[./-])[ \t]*$", re.I)


def _valid_date(m):
    if m["mid"] == "月":
        if not m["end"] or (m["y"] and m["sep"] != "年"):
            return False
    elif not m["y"] or m["mid"] != m["sep"] or m["end"]:
        return False
    try:
        date(int(m["y"] or 2000), int(m["m"]), int(m["d"]))
    except ValueError:
        return False
    return True


def fields(text):
    items = []
    for m in _DATE.finditer(text):
        if _valid_date(m):
            items.append((m.start(), m.end(), m[0]))
    for m in _AMOUNT.finditer(text):
        if not m["prefix"] and not m["unit"]:
            continue
        before = text[max(0, m.start() - 20) : m.start()]
        after = text[m.end() : m.end() + 6]
        if _ORDINAL.search(before):
            continue
        unit = (m["unit"] or "").strip()
        if (
            (unit == "人" and after.startswith(("才", "均", "民", "口")))
            or (unit == "名" and after.startswith("单"))
            or (unit == "项" and after.startswith("目"))
        ):
            continue
        if unit == "周" and after.startswith(("年", "围", "期")):
            continue
        if not unit and re.match(r"(?:\.\d|,\d|[ \t]*[%‰])", after):
            continue
        items.append((m.start(), m.end(), m[0]))
    return sorted(items)


def _digits(value):
    return ("0?" if int(value) < 10 else "") + str(int(value))


def _number(num):
    integer, sep, frac = num.partition(".")
    digits = integer.replace(",", "").replace(" ", "")
    groups = [digits[max(0, i - 3) : i] for i in range(len(digits), 0, -3)]
    # Either a consistently grouped sequence or an ungrouped number.
    body = (
        digits
        if len(groups) == 1
        else f"(?:{digits}|{','.join(reversed(groups))}|{' '.join(reversed(groups))})"
    )
    return body + (r"\." + frac if sep else "")


def typed_pattern(value):
    if (m := _DATE.fullmatch(value)) and _valid_date(m):
        year = m["y"]
        month = _digits(m["m"])
        day = _digits(m["d"])
        c = rf"{month}{_SPACE}月{_SPACE}{day}{_SPACE}[日号號]"
        body = c
        if year:
            body = rf"{year}(?:{_SPACE}年{_SPACE}{c}|-{month}-{day}|/{month}/{day})"
        return re.compile(r"(?<![\d.])" + body + r"(?:(?<=[日号號])|(?!\d))")
    m = _AMOUNT.fullmatch(value)
    if not m or not (m["unit"] or m["prefix"]):
        return None
    unit = (m["unit"] or "").strip()
    prefix = (m["prefix"] or "").strip()
    head = r"(?<![a-z0-9.+\-#])(?<!\d,)"
    if not prefix and not m["sign"] and len(m["num"].partition(".")[0]) == 3:
        head += r"(?<!\d )"
    body = re.escape(m["sign"]) + (re.escape(prefix) + _SPACE if prefix else "") + _number(m["num"])
    if unit:
        body += _SPACE + re.escape(unit)
    tail = r"(?![a-z0-9])" if not unit or unit.isascii() else ""
    if unit.endswith(("人", "户")):
        tail += r"(?!次|民币|民幣)"
    elif unit.endswith("个"):
        tail += r"(?!百分点|百分點|月)"
    if not unit:
        tail += r"(?![.,]\d|[ \t]*[%‰万亿千萬億百]|[ \t]*(?:million|billion|thousand|[kmb])\b)"
    elif unit in {"million", "billion"}:
        tail += r"(?![ \t]+(?:people|participants?|users?|dollars?|usd|eur|cny|hkd)\b)"
    return re.compile(head + body + tail)
