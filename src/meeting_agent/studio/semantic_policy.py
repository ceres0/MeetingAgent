"""Escalate single-citation claims only with a localized semantic discrepancy."""

from math import fsum

from meeting_agent.studio.automatic_review import choose as previous
from meeting_agent.studio.claim_edges import bind
from meeting_agent.studio.evidence_router import Choice
from meeting_agent.studio.relation_weights import WEIGHTS
from meeting_agent.studio.support_graph import observation

ISSUES = {"T": "semantic_subject", "S": "semantic_scope", "C": "semantic_cause"}
LABELS = {
    "semantic_subject": "请核对是谁做了这件事，以及涉及哪个对象。",
    "semantic_scope": "请核对适用范围、统计口径或进展阶段。",
    "semantic_cause": "请核对原话是否支持这层因果关系。",
}
DETAILS = {
    "semantic_subject": "原话和简写都提到了相关内容，动作和参与方的对应关系可能有变化。",
    "semantic_scope": "保留了同一事项或数值，附近的限制条件可能已改变。",
    "semantic_cause": "原话中的两件事可能仅仅并列出现，也可能是相反的因果方向。",
}
# A swapped pair is counterevidence. A possible reattachment has
# a higher burden than a localized loss of a statistical qualifier.
DIRECT = {"parallel", "inversion", "backwards"}
LOCAL = {"basis", "base", "extent", "period", "reverse", "actual", "force", "cause"}
LOCAL_CUT = -1.0
INDIRECT_CUT = 1.5


class RelationChoice(Choice):
    def public(self):
        return {
            "route": {
                "action": self.action,
                "mode": self.mode,
                "check": self.check,
                "detail": DETAILS[self.issue],
            }
        }


def margin(src, dst, edges):
    values = observation(src, dst, edges)
    return WEIGHTS["bias"] + fsum(WEIGHTS.get(k, 0) * v for k, v in values.items())


def priority(edge):
    if edge.channel in DIRECT:
        return 2
    return int(edge.channel in LOCAL)


def withdraw(edge, score):
    if edge.channel in DIRECT:
        return True
    return score >= (LOCAL_CUT if edge.channel in LOCAL else INDIRECT_CUT)


def choose(source, claim, *, strict=False, exhaustive=False):
    old = previous(source, claim, strict=strict)
    if not source or not claim or source == claim or len(source) > 600 or len(claim) > 800:
        return old
    if not exhaustive and old.action == "withhold":
        return old
    edges = list(bind(source, claim))
    if not edges and not exhaustive:
        return old
    score = margin(source, claim, edges)
    if not edges or old.action == "withhold":
        return old
    edge, span = max(edges, key=lambda item: (priority(item[0]), item[0].evidence))
    veto = strict or withdraw(edge, score)
    if not veto and old.action == "remind":
        return old
    return RelationChoice(
        ISSUES[edge.kind],
        span,
        "withhold" if veto else "remind",
        old.mode,
        "semantic",
        old.attempts + ("semantic",),
    )
