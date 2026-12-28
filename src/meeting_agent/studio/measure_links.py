"""Resolve a figure against the metric and reporting basis nearest to it.

This reader does not do arithmetic or create facts. It abstains when more
than one source metric can own a figure. No weights, issuer names or dates
are specific to a meeting. A pronoun is not a usable metric.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

# Longest labels first. Retain the basis separately from the head noun.
METRICS = {
    "margin": "净利润率 销售净利率 净利率",
    "gross_rate": "销售毛利率 毛利率",
    "gross": "毛利润 毛利",
    "net": "净利润 净利",
    "equity": "净资产 股东权益 所有者权益",
    "roe": "净资产收益率",
    "assets": "资产总额 总资产",
    "revenue": "营业收入 营收",
    "total_revenue": "营业总收入",
    "operating": "营业利润",
    "profit": "利润总额",
    "order": "合同订单 订单金额 订单额 订单",
    "backlog": "在手订单",
    "volume": "销售量 销量",
    "production": "生产量 产量",
    "capacity": "产能",
    "cash": "现金流量净额 现金流净额 现金流量 现金流",
    "investment": "研发投入",
    "expense": "研发费用",
}
WORDS = {word: k for k, v in METRICS.items() for word in v.split()}
HEAD = re.compile("|".join(sorted(WORDS, key=lambda x: (-len(x), x))))
MODIFIERS = {
    "parent": re.compile(
        r"归母|归属(?:于)?(?:上市公司|本公司|公司|母公司|发行人)?(?:普通股)?(?:股东|所有者|母公司)"
    ),
    "adjusted": re.compile(r"扣非|扣除非经常性损益"),
    "operating": re.compile(r"经营活动(?:产生)?|经营性"),
    "financing": re.compile(r"筹资活动(?:产生)?|筹资性"),
    "investing": re.compile(r"投资活动(?:产生)?|投资性"),
}
DIGIT = re.compile(
    r"(?<![\d.])(?P<sign>[-+]?)(?P<n>\d+(?:\.\d+)?)(?P<unit>个百分点|[%‰]|(?:万亿|[亿万千百])?(?:美元|元)|[万亿]?(?:件|台|辆|吨|笔|套))"
)
MORE = re.compile(r"(?P<head>[一-鿿]{2})(?P<n>\d+)余(?P<unit>人|户|家|名|个|套|台|件|笔|辆|次)")
POSITIVE = re.compile(r"\(\+(?P<n>\d+(?:\.\d+)?[%‰])\)")
BREAK = re.compile(r"[。；;！？!?\n]|,(?!\d{3}(?:\D|$))")
UP = re.compile(r"(?:增长|增加|提升|提高|上升|上涨|递增|增幅|升|增)(?:了|约)?$")
DOWN = re.compile(r"(?:减少|下跌|降低|下降|降幅|下滑|下降了|降|减)(?:了|约)?$")
ROLE = re.compile(r"同比|环比")
NEGATED = re.compile(r"未|不|没有|跌幅|亏损|负增长")
REPORTING = {
    "net": ("parent", "adjusted"),
    "equity": ("parent",),
    "cash": ("operating", "financing", "investing"),
}


@dataclass(frozen=True)
class Link:
    metric: str
    basis: frozenset
    value: tuple[str, str]
    reference: str
    direction: int
    raw: str
    term: str
    label: str


def text_view(s):
    s = unicodedata.normalize("NFKC", s).replace("−", "-")
    s = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", s)
    return re.sub(r"[ \t]", "", s)


def links(s):
    text = text_view(s)
    nouns = list(HEAD.finditer(text))
    for v in DIGIT.finditer(text):
        # Attribute a short "同比..." continuation to the preceding subject.
        # Never cross sentence / semicolon boundaries or two continuations.
        heads = [x for x in nouns if x.end() <= v.start() and v.start() - x.end() <= 46]
        if not heads:
            continue
        h = heads[-1]
        tail = text[h.end() : v.start()]
        if re.search(r"[。;!?\n]", tail) or len(BREAK.findall(tail)) > 1:
            continue
        if "," in tail and not re.match(
            r"(?:同比|环比|较|比|增长|下降|上升|同比增幅|增加)", tail.rsplit(",", 1)[-1]
        ):
            continue
        if "分别" in tail and len(heads) > 1 and "、" in text[heads[-2].end() : h.start()]:
            continue
        before = re.split(r"[,。;!?\n、]", text[max(h.start() - 36, 0) : h.start()])[-1]
        noun = WORDS[h[0]]
        scope = set()
        label = h[0]
        for role in REPORTING.get(noun, ()):
            if match := MODIFIERS[role].search(before):
                scope.add(role)
                label = match[0]
        reference = ROLE.findall(tail)
        prefix = tail.rsplit(",", 1)[-1]
        sign = v["sign"]
        direction = 0
        if not NEGATED.search(prefix) and v["unit"] in ("%", "‰"):
            direction = (
                1
                if UP.search(prefix) or sign == "+"
                else -1
                if DOWN.search(prefix) or sign == "-"
                else 0
            )
        yield Link(
            noun,
            frozenset(scope),
            (v["n"], v["unit"]),
            reference[-1] if reference else "",
            direction,
            v[0],
            h[0],
            label,
        )


def unique_index(text):
    counts = Counter((v["n"], v["unit"]) for v in DIGIT.finditer(text_view(text)))
    return {v.value: v for v in links(text) if counts[v.value] == 1}


def measure_issue(source, claim):
    if len(source) > 600 or len(claim) > 800 or source == claim or not re.search(r"\d", claim):
        return None, None
    original = unique_index(source)
    for curr in links(claim):
        prev = original.get(curr.value)
        if not prev:
            continue
        different = prev.metric != curr.metric
        period = prev.reference and curr.reference and prev.reference != curr.reference
        if different or period or prev.basis != curr.basis or prev.direction * curr.direction < 0:
            word = prev.reference if period else prev.term if different else prev.label
            span = None
            if source.count(word) == 1:
                offset = source.index(word)
                span = [offset, offset + len(word)]
            issue = "metric" if different else "basis" if prev.basis != curr.basis else "comparison"
            return "measure_" + issue, span
    return None, None


def equivalent_notation(source, claim):
    """Narrow, temporary comparison views. Never edit a citation or draft."""
    if len(source) > 600 or len(claim) > 800:
        return source, claim
    if "余" in source and "超" in claim:

        def replace(match):
            head, n, unit = match.groups()
            exact = re.escape(head) + r"超(?:过)?" + re.escape(n + unit)
            if re.search(exact, claim):
                return head + "超过" + n + unit
            return match[0]

        source = MORE.sub(replace, source)
    if "+" not in claim and "＋" not in claim:
        return source, claim
    # A shorthand positive change next to a level is legitimate only when
    # both figures attach unambiguously to the same metric in both texts.
    old = unique_index(source)
    current = list(links(claim))
    aliases = {}
    for level, change in zip(current[:-1], current[1:], strict=True):
        actual = old.get(change.value)
        amount = old.get(level.value)
        if not amount or not actual or not change.raw.startswith("+"):
            continue
        if level.value[1] in {"%", "‰", "个百分点"} or not actual.reference:
            continue
        if len({(p.metric, p.basis) for p in (level, amount, change, actual)}) != 1:
            continue
        if actual.direction != 1 or change.direction != 1 or level.raw != amount.raw:
            continue
        short = "(" + change.raw + ")"
        body = text_view(claim)
        if body.count(short) == 1 and level.raw + short in body:
            aliases[change.raw[1:]] = actual.reference + "增长" + change.raw[1:]
    if aliases:
        claim = POSITIVE.sub(
            lambda m: "(" + aliases[m[1]] + ")" if m[1] in aliases else m[0], text_view(claim)
        )
    return source, claim
