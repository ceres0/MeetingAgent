"""Bounded review using evidence frames, followed by local alerts if necessary."""

import re
from collections.abc import Iterator
from dataclasses import replace

from meeting_agent.studio.claim_context import LABELS, preserved, statistics, status
from meeting_agent.studio.evidence_router import Choice
from meeting_agent.studio.relation_evidence import VALUE, attachment_checks, number_checks
from meeting_agent.studio.route_checks import Finding, assess, probes

# A value-ledger conflict is a different observation from a dropped adverb.
# Document counts and prior smoothing are reproduced by confirm_fit.
WEIGHTS = {
    "absolute": 0.5,
    "actor": 0.666667,
    "aspiration": 0.666667,
    "bounded_value": 0.6,
    "capability": 0.714286,
    "completed": 0.333333,
    "directional": 0.5,
    "inequality": 0.5,
    "interval": 0.6,
    "limited_time": 0.6,
    "opinion": 0.5,
    "owner": 0.846154,
    "owner_shift": 0.6,
    "planned_event": 0.8,
    "possibility": 0.5,
    "projected_amount": 0.666667,
    "projection": 0.333333,
    "ranking": 0.5,
    "reference": 0.5,
    "specificity": 0.6,
    "state": 0.666667,
    "subset": 0.416667,
}
MINIMUM = 0.5
DETAIL = {
    "route_direction": "同一数值对应的上下界方向相反。",
    "route_cutoff": "原话给出了更具体的统计截止点，改写保留数字却使用整段期间。",
    "route_event_year": "年份在原话里修饰某次事件，改写没有保留该事件。",
    "route_party": "原话与改写中，参与方相对动作的位置发生变化。",
    "route_object": "并列的对象未必都对应同一个动作。",
    "route_ratio": "相同比例附近的比较基数或对象不同。",
    "route_intensity": "没有显著影响并不能推出完全没有影响。",
    "route_completion": "同一事项的进度表述不同，尚不能确认已经完成。",
}


class Review(Choice):
    def public(self):
        if self.check not in ("binding", "attachment"):
            return super().public()
        if self.issue in LABELS:
            explanation = (
                "同一数值附近的统计范围发生变化。"
                if self.check == "binding"
                else "改写仍在谈论这项内容，但改变了判断的范围或强度。"
            )
        else:
            explanation = DETAIL.get(self.issue, "数值和相关事项还在，预测的限定可能丢失。")
        return {
            "route": {
                "action": self.action,
                "mode": self.mode,
                "check": self.check,
                "detail": explanation,
            }
        }


def candidates(source, pair, alert, tried) -> Iterator[Finding]:
    src, dst = pair
    if not src or src == dst:
        return
    # Only open each local ledger when there is an anchor to check.
    if VALUE.search(src) and VALUE.search(dst):
        tried.append("binding")
        yield from statistics(src, dst)
        for signal in number_checks(src, dst):
            yield replace(signal, tool="binding")
    if re.search(
        r"\d{4}年|[a-zA-Z]{3}|(?:以|用|将|把).{2,10}(?:对外|对内|用于|向外|向内)|影响|进行|推进|开展|开始|基本|完成|之一|感受|观点|个人|可能|依我看",
        src,
    ):
        tried.append("attachment")
        yield from status(src, dst)
        for signal in attachment_checks(src, dst):
            if preserved(signal, src, dst):
                continue
            yield replace(signal, tool="attachment")
    for item in probes(source, pair, alert, tried):
        if preserved(item, src, dst):
            continue
        if item.family == "aspiration" and re.search(
            "努力|力图|力求|力争|争取|愿景|试图|志在|谋求|积极争取", dst
        ):
            continue
        if item.family == "bounded_value" and re.search(r"±|上下浮动|浮动区间|区间内|正负", dst):
            continue
        if (
            item.family == "projection"
            and item.marker == "未来"
            and not re.search("未来|将|预计|或|有望", dst)
            and re.search("下降|减少|增长|下滑|上升|降低", dst)
        ):
            yield Finding("directional", item.issue, item.marker, item.tool)
        else:
            yield item


def find_all(source, claim):
    pair, alert = assess(source, claim)
    tried = []
    return list(candidates(source, pair, alert, tried)), alert, tried


def strong(item, weights):
    return weights.get(item.family, 0) >= MINIMUM


def choose(source, claim, *, strict=False):
    pair, (issue, span) = assess(source, claim)
    attempts = []
    mode = "strict" if strict else "auto"
    for item in candidates(source, pair, (issue, span), attempts):
        start = source.find(item.marker)
        exact = (
            [start, start + len(item.marker)]
            if item.marker and start >= 0 and source.count(item.marker) == 1
            else None
        )
        if strong(item, WEIGHTS) or strict:
            return Review(item.issue, exact, "withhold", mode, item.tool, tuple(attempts))
        if not issue:
            issue, span = item.issue, exact
    if issue:
        return Choice(
            issue, span, "withhold" if strict else "remind", mode, "context", tuple(attempts)
        )
    return Choice(mode=mode, attempts=tuple(attempts))
