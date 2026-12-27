"""Check quantities against the actual cited wording, without converting units.

Exact sentence skeletons can license a reversible edit. In a paraphrase, a
missing quantity or conflicting local label is only a reason to flag it.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

_UNITS = """
% ％ ‰ 个百分点 個百分點 百分点 百分點 基点 基點 成
元 块钱 美元 港元 歐元 欧元 人民币 人民幣 人 人次 次 家 户 戶 套 份 批 项 項 个 個 名 笔 件 台 座 辆 列 艘 班 单 款 条 條
公顷 公頃 平方米 平方公里 平方千米 亩 畝 吨 噸 千克 公斤 毫克 微克 克 斤 公里 千米 米 厘米 毫米 升 毫升
个月 個月 周 週 天 小时 小時 分钟 分鐘 毫秒 秒 字节
""".split()
_SCALE = "万亿 万億 萬億 万 萬 亿 億 千 百".split()
# Whitelist dimensions after an optional scale. '万' in a name and a plain
# year are not independent quantities here. Dates are checked in grounding.
_SCALED = "元 美元 人民币 人民幣 港元 欧元 人 人次 次 家 户 戶 套 份 项 項 个 個 名 笔 件 台 座 辆 单 条 條 公顷 平方米 平方公里 亩 吨 噸 千克 公斤 公里 千米 米".split()
_DIMENSION = "|".join(sorted(_UNITS, key=len, reverse=True))
_MULTIPLE = (
    "(?:" + "|".join(_SCALE) + ")(?:" + "|".join(sorted(_SCALED, key=len, reverse=True)) + ")"
)
_ENGLISH = (
    r"(?:percentage[ \t]+points?|per[ \t]?cent|basis[ \t]+points?|bps|USD|HKD|CNY|EUR|"
    r"seconds?|milliseconds?|minutes?|hours?|days?|months?|GB|MB|KB|kg|km|ms|"
    r"million|billion|dollars?)(?![a-z])"
)
_Q = re.compile(
    r"(?<![0-9０-９.．])(?P<value>[+＋\-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?)[ \t　]*"
    rf"(?P<unit>{_MULTIPLE}|{_DIMENSION}|{_ENGLISH})",
    re.I,
)
_UP = "增长 增長 上升 上涨 上漲 增加 提升 提高 回升 增幅 上调 擴大 扩大 增至 升至 提至 rise rose increased grew up".split()
_DOWN = "下降 降低 下跌 减少 減少 回落 跌幅 下调 縮小 缩小 减至 減至 降至 跌至 fell decreased dropped down".split()
_TREND = re.compile(
    r"(?P<word>"
    + "|".join((r"(?<![a-z])" if word.isascii() else "") + word for word in _UP + _DOWN)
    + r")(?:了|[ \t]+by)?[ \t　]*$",
    re.I,
)
_BREAK = re.compile(r"[，。；！？、,;!?\n]")
_LABEL_NOISE = {
    "其中",
    "预计",
    "預計",
    "共计",
    "分别",
    "分別",
    "约为",
    "约",
    "总计",
    "合计",
    "为",
    "了",
    "达到",
    "共有",
    "增加",
    "减少",
    "增长",
    "同比",
    "环比",
    "增长率",
    "因此",
    "目前",
    "the",
    "and",
}
_ALIASES = {
    "條": "条",
    "分鍾": "分钟",
    "分鐘": "分钟",
    "小時": "小时",
    "個月": "个月",
    "週": "周",
    "戶": "户",
    "項": "项",
    "個": "个",
    "公頃": "公顷",
    "畝": "亩",
    "噸": "吨",
    "歐元": "欧元",
    "人民幣": "人民币",
    "percent": "%",
    "个百分点": "百分点",
    "個百分點": "百分点",
    "百分點": "百分点",
    "percentagepoints": "百分点",
    "percentagepoint": "百分点",
    "basispoints": "基点",
    "basispoint": "基点",
    "bps": "基点",
    "基點": "基点",
}
_MARK = "\ufffc"
REASONS = {
    "unit": "相同位置的计量单位不同，请确认原话使用的单位。",
    "value": "相同表述中的数值与原话不同。",
    "binding": "数字出现过，但对应的事项与原话不同。",
    "direction": "数值附近的升降方向或否定语气与原话不同。",
    "missing": "在这些引文里没找到相同数值和单位，请核对原话。",
    "ambiguous": "相关原话给出了多个口径，请先确认适用范围。",
}


def _compact(s):
    return (
        "".join(unicodedata.normalize("NFKC", s).casefold().split())
        .replace("−", "-")
        .replace(_MARK, "�")
    )


@dataclass(frozen=True)
class Amount:
    start: int
    end: int
    value: str
    unit: str
    direction: int
    label: str
    raw: str

    @property
    def pair(self):
        return self.value, self.unit


def amounts(text):
    for m in _Q.finditer(text):
        unit = _compact(m["unit"])
        value = _compact(m["value"]).replace(",", "")
        left = text[max(0, m.start() - 100) : m.start()]
        motion = _TREND.search(left)
        direction = 0
        start = m.start()
        if motion:
            start -= len(left) - motion.start()
            direction = 1 if motion["word"].lower() in _UP else -1
            negated = re.search(
                r"(?:未|没有|並非|并非|不是|不|未能|\bnot)\s*$", left[: motion.start()], re.I
            )
            if negated:
                start -= motion.start() - negated.start()
                # Never silently treat 'did not increase' as 'decreased'.
                direction *= 2
        context = text[max(0, start - 60) : start]
        label = _compact(_BREAK.split(context)[-1]).strip("：:·-")
        label = re.sub(r"(?:为|是|達|达到|達到|約|约|至|共|达到约|为约)$", "", label)
        if len(label) < 2 or label in _LABEL_NOISE:
            label = ""
        yield Amount(
            start, m.end(), value, _ALIASES.get(unit, unit), direction, label, text[start : m.end()]
        )


def _shape(text, values):
    pieces = []
    index = 0
    for value in values:
        pieces.extend((_compact(text[index : value.start]), _MARK))
        index = value.end
    pieces.append(_compact(text[index:]))
    return "".join(pieces)


def _skeletons(claim, values, parsed):
    """Match ordered slots and surrounding language, including series/ranges."""
    pattern = _shape(claim, values).strip("。.!！")
    width = len(re.sub(r"[\W\d_]+", "", pattern))
    if width < 2:
        return []
    matches = []
    for ref, source, points in parsed:
        if len(points) < len(values):
            continue
        shape = _shape(source, points)
        start = shape.find(pattern)
        while start >= 0:
            end = start + len(pattern)
            if width == 2 and (
                (start and shape[start - 1] not in "。！？.!?")
                or (end < len(shape) and shape[end] not in "。！？.!?")
            ):
                start = shape.find(pattern, start + 1)
                continue
            idx = shape.count(_MARK, 0, start)
            matches.append((ref, points[idx : idx + len(values)]))
            start = shape.find(pattern, start + 1)
    return matches


def _opposite(a, b):
    return a.direction * b.direction < 0 or (
        a.direction != b.direction and (abs(a.direction) > 1 or abs(b.direction) > 1)
    )


def _matches(a, b):
    return a.pair == b.pair and not _opposite(a, b)


def _tag(a, b, catalog):
    if a.unit != b.unit:
        return "unit"
    if a.value != b.value:
        return "binding" if a.pair in catalog else "value"
    return "direction"


def _issue(kind, claim, ref=None, source=None):
    return {
        "kind": kind,
        "claim": claim.raw,
        "start": claim.start,
        "end": claim.end,
        "source": source.raw if source is not None else None,
        "location": {"ref": ref, "start": source.start, "end": source.end}
        if source is not None
        else None,
    }


def _same_label(a, b):
    if not a.label or not b.label:
        return False
    # Require a meaningful suffix: different region/product prefixes alone
    # should not be collapsed to a shared generic "growth" or "rate".
    if a.label == b.label:
        return True
    small, big = sorted((a.label, b.label), key=len)
    return len(small) >= 4 and big.endswith(small) and not small.isdecimal()


def _check_slots(line, values, sources, all_pairs):
    if not sources:
        return None
    if any(all(_matches(x, y) for x, y in zip(values, row, strict=True)) for _, row in sources):
        return [], ""
    choices = {tuple((v.pair, v.direction) for v in row) for _, row in sources}
    if len(choices) != 1:
        return [
            _issue("ambiguous", a)
            for i, a in enumerate(values)
            if not all(_matches(a, row[i]) for _, row in sources)
        ], ""
    ref, actual = sources[0]
    issues = []
    proposal = line
    for a, b in reversed(list(zip(values, actual, strict=True))):
        if _matches(a, b):
            continue
        issues.append(_issue(_tag(a, b, all_pairs), a, ref, b))
        proposal = proposal[: a.start] + b.raw + proposal[a.end :]
    return list(reversed(issues)), proposal


def _repeated_slots(line, values):
    """Two indistinguishable fields from different passages need a subject."""
    slots = defaultdict(list)
    for part in re.finditer(r"[^，。；、,;！？!?\n]+", line):
        local = [a for a in values if a.start >= part.start() and a.end <= part.end()]
        if len(local) != 1:
            continue
        a = local[0]
        key = (_compact(line[part.start() : a.start]), _compact(line[a.end : part.end()]), a.unit)
        slots[key].append(a)
    return {a.start for group in slots.values() if len({x.pair for x in group}) > 1 for a in group}


def _series_label(text, start):
    prefix = _compact(re.split("[,，。；;！？!?\n]", text[:start])[-1]).replace("的", "")
    match = re.fullmatch(
        r"(.{1,65}?、.{1,65}?)(?:变动|变化|變動|變化)?(?:分别|分別)(?:为|為|是)?", prefix
    )
    return match[1] if match else ""


def _ordered_rates(line, values, parsed):
    """Disambiguate a single, fully named series, never isolated repeated rates."""
    if not 2 <= len(values) <= 10 or any(a.unit not in {"%", "‰"} for a in values):
        return None
    label = _series_label(line, values[0].start)
    if not label or label.count("、") + 1 != len(values):
        return None

    def contiguous(text, row):
        return all(
            text[x.end : y.start].strip() == "、" for x, y in zip(row[:-1], row[1:], strict=True)
        )

    if not contiguous(line, values):
        return None
    options = []
    for _, text, observed in parsed:
        for i in range(len(observed) - len(values) + 1):
            row = observed[i : i + len(values)]
            if _series_label(text, row[0].start) == label and contiguous(text, row):
                header = text[max(0, row[0].start - 25) : row[0].start]
                rates = bool(
                    re.search(
                        r"(?:变动|变化|變動|變化|增速|增幅|同比|环比|環比)(?:分别|分別)(?:为|為|是)?\s*$",
                        header,
                    )
                )
                options.append((row, rates))
    if len(options) != 1:
        return None
    series, rates = options[0]
    for a, b in zip(values, series, strict=True):
        if not _matches(a, b) or (
            a.direction
            and a.direction != b.direction
            and (not rates or abs(a.direction) != 1 or (a.direction < 0) != b.value.startswith("-"))
        ):
            return [_issue("binding", a)], ""
    return [], ""


def _audit_sentence(line, values, parsed, observed, all_pairs):
    series = _ordered_rates(line, values, parsed)
    if series is not None:
        return series
    direct = _check_slots(line, values, _skeletons(line, values, parsed), all_pairs)
    if direct is not None:
        return direct
    issues = []
    repeated = _repeated_slots(line, values) if len(values) > 1 else set()
    for a in values:
        exact = [(ref, b) for ref, b in observed if a.label and a.label == b.label]
        labeled = exact or [(ref, b) for ref, b in observed if _same_label(a, b)]
        if a.start in repeated and len({b.pair for _, b in observed if a.unit == b.unit}) > 1:
            issues.append(_issue("ambiguous", a))
        elif labeled and not any(_matches(a, b) for _, b in labeled):
            if len({(b.pair, b.direction) for _, b in labeled}) == 1:
                ref, b = labeled[0]
                issues.append(_issue(_tag(a, b, all_pairs), a, ref, b))
            else:
                issues.append(_issue("ambiguous", a))
        elif a.pair not in all_pairs:
            issues.append(_issue("missing", a))
        elif not any(_matches(a, b) for _, b in observed):
            issues.append(_issue("direction", a))
    return issues, ""


def audit_quantities(line, turns):
    """Return field-level evidence and an optional, unapplied minimal edit."""
    values = list(amounts(line))
    if not values or not turns:
        return [], ""
    parsed = [(t["id"], t["text"], list(amounts(t["text"]))) for t in turns]
    observed = [(ref, b) for ref, _, points in parsed for b in points]
    all_pairs = {b.pair for _, b in observed}
    # A summary may put independent sentences side by side or reverse their
    # order. Local wording can bind the figures even if both labels are
    # identical (e.g. 'growth rate') or the label follows the number.
    pieces = []
    start = 0
    for m in re.finditer(r"[。！？!?\n]|\.(?=\s|$)|\Z", line):
        fragment = line[start : m.end()]
        if fragment.strip():
            pieces.append((start, fragment))
        start = m.end()
    if len(pieces) < 2:
        return _audit_sentence(line, values, parsed, observed, all_pairs)
    issues = []
    for start, fragment in pieces:
        points = list(amounts(fragment))
        if not points:
            continue
        rows, _ = _audit_sentence(fragment, points, parsed, observed, all_pairs)
        for issue in rows:
            issue["start"] += start
            issue["end"] += start
        issues.extend(rows)
    # Do not synthesize a replacement across multiple source sentences.
    return issues, ""
