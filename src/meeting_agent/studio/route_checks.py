"""Independent, bounded checks for evidence routing.

An alert nominates a possible failure. A second pass asks what object, amount
or event survived and whether an alternative qualifier licenses that wording.
The caller decides how much evidence warrants withdrawing a draft.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from meeting_agent.studio.measure_links import MODIFIERS, measure_issue, text_view, unique_index
from meeting_agent.studio.qualifiers import review_change

CLAUSE = re.compile(r"[,。;!?:\n]")
BASIS = re.compile(r"净(?:利|亏)|净资产|所有者权益|股东权益")
OWNER = re.compile(r"归母|归属|母公司|股东|所有者")
# Markers of a surviving qualification, including conditional and purpose clauses.
SOFT = re.compile(
    r"考虑|尝试|或许|争取|打算|计划|规划|(?<![虚模])拟(?!合)|目标|预计|预期|谋划|希望|或将|可望|有望|展望|预测|建议|筹划|承诺|设想|探索|"
    r"力争|有意|可能|如果|一旦|若|须|需(?!求)|审议|决议|有助于|决定|讨论|方案|倡议|提议|意向|准备|力求|旨在|争做|期望|有待|以期|或可|"
    r"暂定|取决于|视情况|预案|致力于|以便|尚待|致力|预估|尚未|未能|并未|不排除|判断|预判|愿景|设想|意愿|潜力|"
    r"或(?:将|有|会|可|推|于|达|增|减)|据称|猜测|倾向|表决|倡导|意图|待定|提请"
)
FUTURE = re.compile(r"将|未来|下一步|计划中|会于|明年|来年|后续")
LIMIT = re.compile(
    r"最高|最大|最长|最短|上限|下限|不超过|不低于|支持|可(?!靠)|有能力|有条件|通常|约|至多|最多|预计|理论"
    r"|(?<![性功产储智节适职])能(?:够|达|提|降|增|升|减|缩|扩|延|节|超|生|容|实|改|优)"
)
VALUE = r"(?:\d+(?:\.\d+)?(?:[-~至—]\d+(?:\.\d+)?)?|[零一二三四五六七八九十百两]+)"
UNIT = r"(?:个?百分点|%|‰|[万亿千百]?(?:小时|分钟|个月|人次|万元|千瓦时|元|度|倍|台|件|吨|天|个|条|次|年|套|人|公里|月|家)|万|亿)"
AMOUNT = re.compile(r"(?<![.\d])" + VALUE + UNIT)
POTENTIAL = re.compile(
    r"(?<![性功产储智节适职不未无否])(?P<modal>可以|可|能够|能)(?P<verb>达到|达|增长|提高|提升|增加|减少|下降|降低|缩短|延长|节约|节省|容纳|生产|实现|超过)"
    r"(?:约|至)?(?P<quantity>" + VALUE + UNIT + ")"
)
MODAL = re.compile(
    r"(?P<attempt>考虑(?!到)|尝试|拟于|拟将|(?<![模虚起草比摹])拟(?!回复|答复|议|稿|定|写|合|态|人)|"
    r"计划(?=新|增|明|投|开|建|提|达|于|完|推|进|启|扩|降|减|实|组|发|引|在|于|采购|拓)|规划(?=业务|范围|项目|建设)|是成为)"
    r"|(?P<prediction>预计|预期|或将|有望|可能|将会|未来)"
    r"|(?P<scope>阶段性|暂时性|短期性|(?<![大绝多])部分|少数|个别|特定)"
    r"|(?P<ability>可有效|可以|能够|有助于|可(?:以)?(?=提|增|节|改|降|优|缩|扩))"
)
COMPLETE = re.compile(
    r"已经|已(?:经|达|提|实|增|降|完|进|将|为|在|开|建|获)|实现了|完成了|提升了|优化了|减少了|提高了|降低了|增加了|改善了|缩短了"
)


@dataclass(frozen=True)
class Finding:
    family: str
    issue: str
    marker: str
    tool: str


def numeric_basis(src, dst):
    """Require a unique shared metric and exact value, even with another alert first."""
    if OWNER.search(dst):
        return
    # Net profit and net loss have the same reporting dimension, but not
    # polarity. Never use the alias to attest that either amount is correct.
    left = unique_index(src.replace("净亏损", "净利润"))
    right = unique_index(dst.replace("净亏损", "净利润"))
    for amount, original in left.items():
        proposal = right.get(amount)
        if (
            proposal
            and proposal.metric == original.metric
            and original.metric in {"net", "equity"}
            and "parent" in original.basis
            and "parent" not in proposal.basis
        ):
            yield Finding("owner", "measure_basis", original.label, "metric")
            return


def projected_amount(src, dst):
    for m in POTENTIAL.finditer(src):
        number = m["quantity"]
        exact = re.compile(r"(?<![\d.])" + re.escape(number) + r"(?![0-9])")
        where = list(exact.finditer(dst))
        if len(where) != 1 or len(exact.findall(src)) != 1:
            continue
        start = where[0].start()
        prefix = CLAUSE.split(dst[:start])[-1][-20:]
        # Chinese paraphrases can move a bound to the end of a noun phrase.
        # Stop at the next clause to avoid borrowing a second prediction.
        suffix = CLAUSE.split(dst[where[0].end() :], maxsplit=1)[0][:14]
        if any(x.start("quantity") == start for x in POTENTIAL.finditer(dst)):
            continue
        if SOFT.search(prefix) or FUTURE.search(prefix) or LIMIT.search(prefix):
            continue
        if (
            re.match(r"(?:左右|上下|以内|为上限|的能力)", suffix)
            or SOFT.search(suffix)
            or LIMIT.search(suffix)
        ):
            continue
        yield Finding("capability", "qualifier_bound", m["modal"] + m["verb"], "quantity")


def target_of(src, dst, m):
    """Align a nearby content phrase; a copied date by itself is insufficient."""
    tail = CLAUSE.split(src[m.end() :], maxsplit=1)[0][:24]
    if not tail or tail.startswith(("的", "书", "性", "内")):
        return None
    matches = SequenceMatcher(None, tail, dst, autojunk=False).get_matching_blocks()
    best = max(matches, key=lambda block: block.size)
    token = tail[best.a : best.a + best.size]
    if best.size < 4 or src.count(token) != 1 or dst.count(token) != 1:
        return None
    if best.a > 6:
        # If a list was reordered, require a second alignment in this
        # very clause near the original operator, not just a shared topic.
        linked = any(
            x.a <= 6
            and x.size >= 2
            and 0 < best.b - x.b <= 14
            and not CLAUSE.search(dst[x.b : best.b])
            for x in matches
        )
        if not linked:
            return None
    if not re.search("[一-鿿]{2}", re.sub(r"\d+[年月日号]", "", token)):
        return None
    if CLAUSE.search(token):
        return None
    before = CLAUSE.split(dst[: best.b])[-1][-18:]
    after = CLAUSE.split(dst[best.b + best.size :], maxsplit=1)[0][:9]
    return before + token + after


def event_status(src, dst, trigger):
    for m in MODAL.finditer(src):
        if m[0] in dst and m[0] != "拟":
            continue
        part = target_of(src, dst, m)
        if not part:
            continue
        if m.lastgroup == "scope":
            if not re.search(
                r"暂|阶段|一度|短期|当时|曾经|部分|一些|主要|少数|个别|特定|有些|相关|若干|少量|局部",
                part,
            ):
                if m[0].endswith("性"):
                    yield Finding("limited_time", "route_temporary", m[0], "event")
                else:
                    head = src[m.end() : m.end() + 2]
                    if (
                        re.fullmatch("[一-鿿]{2}", head)
                        and head in part
                        and not head.startswith(("能", "人", "为", "可", "对象"))
                    ):
                        yield Finding("subset", "scope", m[0], "event")
        elif SOFT.search(part):
            continue
        elif m.lastgroup == "attempt":
            if (
                FUTURE.search(part)
                or LIMIT.search(part)
                or re.search("定位|意在|研究|试图|含有|希望|酝酿", part)
            ):
                continue
            if m[0] in ("计划", "规划") and re.search(
                r"(?:激励|持股|发展|规划|行动|五年|工作)$", src[max(0, m.start() - 5) : m.start()]
            ):
                continue
            yield Finding("planned_event", "qualifier_plan", m[0], "event")
        elif m.lastgroup == "ability" and COMPLETE.search(part) and not LIMIT.search(part):
            # Require the very same predicate to have gained perfective
            # aspect, not the mere presence of 已 in a different event.
            predicate = src[m.end() : m.end() + 2]
            if (predicate + "了" in part or "已" + predicate in part) and not re.search(
                r"当前|正在|已实现", src[max(0, m.start() - 10) : m.start()]
            ):
                yield Finding("capability", "qualifier_capacity", m[0], "event")
        elif m.lastgroup == "prediction" and not FUTURE.search(part) and not LIMIT.search(part):
            if trigger == "qualifier_forecast" or COMPLETE.search(part) or AMOUNT.search(part):
                yield Finding("projection", "qualifier_forecast", m[0], "event")


def assess(source, claim):
    """Preserve the original warning independently of the new decision."""
    if not source or not claim or len(source) > 600 or len(claim) > 800 or source == claim:
        return ("", ""), (None, None)
    src, dst = text_view(source), text_view(claim)
    if src == dst:
        return ("", ""), (None, None)
    issue, span = measure_issue(source, claim)
    if not issue:
        issue, span = review_change(source, claim)
    return (src, dst), (issue, span)


def probes(source, pair, alert, tried):
    """Schedule local checks by applicability. Caller can stop after any yield."""
    src, dst = pair
    issue, span = alert
    if not src or not dst:
        return
    if BASIS.search(dst) and MODIFIERS["parent"].search(src) and re.search(r"\d", dst):
        tried.append("metric")
        yield from numeric_basis(src, dst)
    if POTENTIAL.search(src) and AMOUNT.search(dst):
        tried.append("quantity")
        yield from projected_amount(src, dst)
    if issue in {"qualifier_period", "qualifier_name"}:
        tried.append("specificity")
        yield Finding("specificity", issue, source[slice(*span)] if span else "", "specificity")
    if MODAL.search(src):
        tried.append("event")
        yield from event_status(src, dst, issue)


def investigate(source, claim):
    """Collect every candidate for calibration only."""
    pair, alert = assess(source, claim)
    tried = []
    return list(probes(source, pair, alert, tried)), alert, tried
