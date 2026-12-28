"""Reconstruct two local frames around the same fact before comparing roles.

Enforce uniqueness on both sides. An amount without a supported association
is not an instruction to infer a date, participant, or market definition.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from meeting_agent.studio.route_checks import CLAUSE, SOFT, Finding

VALUE = re.compile(
    r"(?<![.\d])\d+(?:\.\d+)?(?:个百分点|[%‰]|[万亿]?(?:吨|元|度|个|件|套|辆|台|户|笔|人|家|千瓦)|个月|天|小时|倍|亿|万)"
)
CUTOFF = re.compile(
    r"(?:截止到?|截至)(?P<time>目前|现在|当日|今日|当时|本月末|(?:\d{4}年)?\d{1,2}月(?:[末底]|\d{1,2}[日号])?)"
)
PERIOD = re.compile(r"第?[一二三四1234]季度|[上下]半年|全年|全季|\d{4}年度")
PARTIAL = re.compile(r"截[止至]|目前|至今|迄今|[0-9]+月|前[一二三四五六七八九十0-9]+个?月")
LOW = re.compile(r"(?<![未不])(?:超过|高于|多于|大于|超|逾)$")
HIGH = re.compile(
    r"(?:最高|最长|最大|至多|不超过|不多于|少于|低于|小于)(?:可|将|能够)?(?:达到|达|为)?$"
)
PROPORTION = re.compile(r"市场份额|市占率|市场占有率")
TOTAL = re.compile(r"公司|本部|集团|母公司|整体|全部|全体")
FUTURE = re.compile(
    r"(?:将|未来|预计|可)(?:占|达到|提升|增长|提高|减少|增加|降低|产出|产生|实现|创造|提供|达)"
)
HEDGE = re.compile(
    r"将|预|可|约定|目标|计划|支持|最高|上限|未来|预计|建成后|有望|投产后|考虑|有机会|有条件|或达|估计"
)
PERIOD_EVENT = re.compile(r"(\d{4})年(?:[、及和至-](\d{4})年)?([^,。;的]{2,6})的([^,。;]{2,28})")
LIST = re.compile(r"([一-鿿]{2})([a-zA-Z][a-zA-Z0-9-]{2,})[和及与、]([a-zA-Z][a-zA-Z0-9-]{2,})")
INSTRUMENT = re.compile(
    r"(?:以|用|将|把)([一-鿿a-zA-Z]{3,10}?)(?:对外|对内|用于|向外|向内)([一-鿿]{2})"
)
NO_IMPACT = re.compile(r"(?:不(?:会)?|无|没有)[^,。;]{0,12}?(?:重大|明显|实质性|显著)(?:的)?影响")
ABSOLUTE = re.compile(r"不(?:会)?影响|无影响|没有影响|毫无影响|并无影响")
IN_PROGRESS = re.compile(r"(?:正在|正进行|进行|推进|开展|开始)(?:中)?([^,。;]{1,27})")
FINISHED = re.compile(r"(?:已完成|已建成|实现|正式投产|已经完成|已经实现)([^,。;]{1,27})")


def overlap(a, b, n=3):
    return any(a[i : i + n] in b for i in range(len(a) - n + 1))


def unique_values(text):
    seen = {}
    for m in VALUE.finditer(text):
        seen[m[0]] = None if m[0] in seen else m.start()
    return {k: i for k, i in seen.items() if i is not None}


@dataclass(frozen=True)
class Frame:
    local: str
    previous: str
    after: str

    @classmethod
    def at(cls, text, position, value):
        prefix = text[:position].rsplit("。", 1)[-1][-64:]
        return cls(
            CLAUSE.split(prefix)[-1],
            prefix,
            CLAUSE.split(text[position + len(value) :], maxsplit=1)[0][:15],
        )


def inverted(a, b, source):
    for verb in ("为", "是", "属", "由"):
        if verb not in a or verb not in b:
            continue
        predicate = a.rsplit(verb, 1)[1]
        actor, patient = b.rsplit(verb, 1)
        for length in range(2, min(len(predicate), len(patient)) - 1):
            if predicate[-length:] != patient[-length:]:
                break
            first, second = predicate[:-length], patient[:-length]
            if (
                len(first) >= 2
                and len(second) >= 2
                and actor.endswith(first)
                and second in source
                and first not in second
                and second not in first
            ):
                return True
    return False


def proportion(a, b):
    if "占" not in a or "占" not in b:
        return False
    left, base = a.rsplit("占", 1)
    target, after = b.rsplit("占", 1)
    if len(base) < 4:
        return False
    if (
        TOTAL.search(base)
        and not TOTAL.search(after)
        and after
        and base.endswith(after[-1])
        and len(after) >= 2
    ):
        return True
    if len(after) <= 3 and any(
        base[i : i + 3] in left and base[i : i + 3] in target for i in range(len(base) - 2)
    ):
        return True
    return False


def number_checks(source, claim):
    left, right = unique_values(source), unique_values(claim)
    for value, i in left.items():
        if value not in right:
            continue
        a = Frame.at(source, i, value)
        b = Frame.at(claim, right[value], value)
        x, y = a.local, b.local
        if LOW.search(x) and HIGH.search(y) or HIGH.search(x) and LOW.search(y):
            yield Finding("inequality", "route_direction", value, "quantity")
        asof = CUTOFF.search(a.previous[-28:])
        if asof and not PARTIAL.search(b.previous):
            times = PERIOD.findall(b.previous)
            if times and times[-1] in source and overlap(a.previous[-28:][asof.end() :], y, 2):
                yield Finding("interval", "route_cutoff", asof[0], "specificity")
        if inverted(x, y, source[: i - len(x)]):
            yield Finding("actor", "route_party", value, "event")
        if value.endswith("%"):
            if PROPORTION.search(y) and not PROPORTION.search(source) and "占" in x:
                yield Finding("reference", "route_ratio", value, "metric")
            elif proportion(x, y) and not TOTAL.search(b.previous.rsplit(";", 1)[-1]):
                yield Finding("reference", "route_ratio", value, "metric")
        if FUTURE.search(x) and not (HEDGE.search(y) or SOFT.search(y) or HEDGE.search(b.after)):
            if overlap(x, y, 3) or (value.endswith("%") and "占" in x and "占" in y):
                yield Finding("projected_amount", "qualifier_forecast", value, "quantity")


def attachment_checks(source, claim):
    for m in PERIOD_EVENT.finditer(source):
        if m[1] not in claim or m[2] and m[2] not in claim or m[3] in claim:
            continue
        last = m[2] or m[1]
        if not re.search(
            r"交付|投建|投产|发行|出资|签署|成立|开业|启动|并购|收购|建设|设立|投资|购入|引入|建成|开发|立项",
            m[3],
        ):
            continue
        if claim.count(last) == 1 and overlap(m[4], claim[claim.index(last) + 4 :], 3):
            yield Finding("interval", "route_event_year", m[3], "specificity")
    for m in LIST.finditer(claim):
        verb, x, y = m.groups()
        if (
            source.count(x) == source.count(y) == 1
            and verb + x not in source
            and verb + y in source
        ):
            if source.index(x) < source.index(verb + y) and CLAUSE.search(
                source[source.index(x) : source.index(verb + y)]
            ):
                yield Finding("actor", "route_object", y, "event")
    for m in INSTRUMENT.finditer(source):
        x, verb = m.groups()
        if source.count(x) == claim.count(x) == 1 and x + verb not in source:
            p = claim.index(x)
            tail = claim[p + len(x) :]
            if re.search(r"(?:^|[,:。;]|因|由于|通过)$", claim[:p]) and (
                tail.startswith(verb)
                or re.match(r"[一-鿿]{2}", tail)
                and tail[:2] in source[m.end() : m.end() + 36]
            ):
                yield Finding("actor", "route_party", x, "event")
    if (m := NO_IMPACT.search(source)) and ABSOLUTE.search(claim) and not NO_IMPACT.search(claim):
        if not ABSOLUTE.search(source):
            yield Finding("absolute", "route_intensity", m[0], "event")
    for old in IN_PROGRESS.finditer(source):
        for current in FINISHED.finditer(claim):
            if current[0] in source or re.search(
                r"争取|有望|将|拟|计划|目标|预计",
                claim[max(0, current.start() - 9) : current.start()],
            ):
                continue
            left, right = old[1], current[1]
            match = SequenceMatcher(None, left, right, autojunk=False).find_longest_match()
            if (
                match.size >= 4
                and not FINISHED.search(old[0])
                and re.search(r"[一-鿿]{2}", left[match.a : match.a + match.size])
            ):
                yield Finding("completed", "route_completion", old[0][:2], "event")
