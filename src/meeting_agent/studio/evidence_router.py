"""Decide whether a single-source warning justifies withholding the answer.

Actions depend on the evidence available for this pair, never user identity,
generator, benchmark set, file format or a running per-user quota.
"""

from dataclasses import dataclass

from meeting_agent.studio.route_checks import assess, probes

# Estimated from one conservative observation per document and family.
# Reproduced by scripts.public_eval.route_experiment. Not probabilities of
# correctness for a particular user or claim.
RELIABILITY = {
    "aspiration": 0.666667,
    "bounded_value": 0.6,
    "capability": 0.714286,
    "limited_time": 0.6,
    "owner": 0.846154,
    "planned_event": 0.818182,
    "projection": 0.666667,
    "specificity": 0.6,
    "subset": 0.444444,
}
CUTOFF = 0.5

DETAIL = {
    "metric": "原话与改写中，同一指标和数值都能唯一对应，但归属限定缺失。",
    "quantity": "两处数值与单位一致，改写可能漏掉了界限或适用条件。",
    "event": "同一事项还在，附近没有找到含义相近的限定。",
    "specificity": "保留了原话所指的对象，但表达比原话更确定。",
    "context": "仅凭这处差异还不能确认原意发生了变化。",
}


@dataclass(frozen=True)
class Choice:
    issue: str | None = None
    span: list[int] | None = None
    action: str = "pass"
    mode: str = "auto"
    check: str = "context"
    attempts: tuple[str, ...] = ()

    def public(self):
        if self.action == "pass":
            return {}
        return {
            "route": {
                "action": self.action,
                "mode": self.mode,
                "check": self.check,
                "detail": DETAIL[self.check],
            }
        }


def choose(source, claim, *, strict=False):
    pair, alert = assess(source, claim)
    tried = []
    weak = None
    mode = "strict" if strict else "auto"
    for signal in probes(source, pair, alert, tried):
        decisive = RELIABILITY.get(signal.family, 0) >= CUTOFF
        if not decisive and not strict:
            weak = weak or signal
            continue
        p = source.find(signal.marker)
        span = None
        if signal.marker and p >= 0 and source.count(signal.marker) == 1:
            span = [p, p + len(signal.marker)]
        return Choice(signal.issue, span, "withhold", mode, signal.tool, tuple(tried))

    issue, span = alert
    if not issue and weak:
        issue = weak.issue
        if weak.marker and source.count(weak.marker) == 1:
            start = source.index(weak.marker)
            span = [start, start + len(weak.marker)]
    if issue:
        return Choice(
            issue, span, "withhold" if strict else "remind", mode, "context", tuple(tried)
        )
    return Choice(mode=mode, attempts=tuple(tried))
