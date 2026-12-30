"""Decide when loss of support under a specific constraint warrants intervention.

Use the same source order, text and citation identifiers throughout. A model
margin is a ranking signal. It cannot decide whether to restore a hard veto.
"""

from meeting_agent.studio import (
    assertion_router,
    context_route,
    predicate_review,
    probe_policy,
    topic_alignment,
)

PROFILE = {"grounded": 0.0, "corroborated_topic": 0.25, "cautious_topic": 0.50}
BROAD = frozenset(("outside", "voice", "summary", "role"))
DETAILS = {
    "edge": (
        "exchange_join",
        "请核对原话是否把这项做法与所写的目的或后果联系起来。分开提及两项内容仍可能缺少因果依据。",
    ),
    "voice": (
        "exchange_speaker",
        "请核对标出的内容由谁说出。只看署名人的发言时，这句话的依据变弱了。",
    ),
    "prompt": (
        "exchange_position",
        "请区分提问中给出的设想与答复中已确认的内容，确认答复能否单独支持这项陈述。",
    ),
    "topic": (
        "exchange_join",
        "两个片段涉及不同议题。请检查这项做法和它针对的对象能否在同一段答复中对应。",
    ),
    "outside": (
        "exchange_credit",
        "邻近发言中也出现了相似表述。请核对当前引用能否独立支持署名和观点。",
    ),
}


def margin(f, weights):
    linear, trees = assertion_router.evaluate(f, *weights)
    return 0.27 * linear + 0.73 * trees


def needs_comparison(score, threshold):
    # A previous withdrawal is final. We also require some concern
    # from both earlier views before inspecting the new alignment.
    return score is not None and 0.25 <= score < threshold


def inspect(local, refs, text):
    from meeting_agent.studio import topic_weights

    report = topic_alignment.match(local, refs, text)
    if report:
        return report, margin(report.values, topic_weights.PARAMETERS)
    return None


def threshold(focus, f):
    """Conditional burden of proof for a specific alignment failure."""
    if focus == "item" or f.get("ongoing") or f.get("plural") or f.get("quoted"):
        return None
    power = f.get("power", 0.0)
    debt = f.get("max_topic_debt", 0.0)
    if focus == "voice" and f.get("max_speaker", 0) > 0.25:
        return 1.0
    if focus == "edge" and power > 0.28 and (debt > 0.15 or f.get("max_orphan", 0) > 0.55):
        return 1.25
    if focus == "prompt" and power >= 0.70 and not f.get("named"):
        return 1.10
    if focus == "topic" and debt >= 0.20:
        return 1.35
    if focus == "outside" and power > 0.40 and (f.get("assigned") or f.get("collective")):
        return 1.35
    return None


def decide(kind, score, focus, f, signal, delta):
    """Choose an explanation only if that alignment helped decide."""
    if score is None or score < 0.25:
        return None
    boundary = threshold(focus, f)
    if boundary is not None and signal >= boundary + delta:
        return focus
    if score < 1.25 + delta:
        return None
    if kind not in BROAD:
        return "original"
    if (
        f.get("power", 0) >= 0.18
        and signal >= 0.65 + delta
        and (
            f.get("max_topic_debt", 0) >= 0.12
            or f.get("max_ask", 0) > 0.35
            or f.get("max_speaker", 0) > 0.30
        )
    ):
        return focus
    return None


def explain(key, report, strict):
    issue, detail = DETAILS[key]
    return issue, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="participant" if key == "voice" else "joint",
            detail=detail,
        ),
        review_evidence=report.evidence,
    )


def review(local, refs, text, existing, *, mode, strict, kind, assessment, rank, gap):
    base = context_route.cut("targeted", kind, text, refs, assessment.values)
    # Rank once, including the lowest threshold reachable by either policy.
    score = rank(local, refs, text, assessment, probe_policy.LOWEST)
    _, cut, original = probe_policy.choose(
        local, refs, text, assessment, kind, base, lambda *_: score, gap
    )
    pair = inspect(local, refs, text) if needs_comparison(score, cut) else None
    if score is None:
        return existing

    def locate(action):
        return predicate_review.locating(kind, assessment.points, strict, action)

    if score >= cut:
        return probe_policy.explain(locate("withhold"), original)
    if pair:
        report, signal = pair
        key = decide(kind, score, report.focus, report.values, signal, PROFILE[mode])
        if key == "original":
            return locate("withhold")
        if key:
            return explain(key, report, strict)
    if not existing and score >= cut - gap:
        return probe_policy.explain(locate("remind"), original)
    return existing
