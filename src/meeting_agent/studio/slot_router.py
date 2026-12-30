"""Route a statement to an evidence test under a fixed local cost ceiling.

Use the existing rank for early exit. Invoke an alignment-only second opinion
only for inferred links still lacking local support. Neither model needs
network access, training data, a particular meeting or a stored speaker.
"""

from dataclasses import dataclass

from meeting_agent.studio import (
    assertion_router,
    context_route,
    predicate_review,
    probe_policy,
    support_policy,
    topic_router,
)
from meeting_agent.studio import (
    slot_alignment as slots,
)

PROFILE = {"traced": 0.0, "careful_trace": 0.25, "narrow_trace": 0.50}
LIMIT = 2.0
MINIMUM = 0.25
REASONS = {
    "voice": (
        "exchange_speaker",
        "标出的内容和改述的署名可能不一致。请确认是在转述，还是本人表态。",
    ),
    "assignment": (
        "exchange_speaker",
        "引用主要来自同一位答复人，未能逐项对应多人分工。请确认哪些是讨论内容，哪些已经分派。",
    ),
    "actor": (
        "exchange_speaker",
        "行动和主语能分别在原话中找到。请确认这件事确实由改述中的一方执行。",
    ),
    "split": (
        "exchange_speaker",
        "原话对并列各方的支持不一样。请逐一确认这项做法是否适用于每一方。",
    ),
    "outside": ("exchange_credit", "这项细节更接近引用外的发言。请确认所选原话能否单独支持改述。"),
    "link": ("exchange_join", "做法和结果分别有相似的原话。请检查它们能否在同一个解释中对应。"),
    "denial": (
        "exchange_position",
        "答复开头有否定表述。请对照相邻提问，核对改述是否误用了问题里的假设。",
    ),
    "premise": ("exchange_position", "有些细节主要来自问句。请核对答复人是否认同问题里的观点。"),
}


@dataclass(frozen=True)
class Reading:
    topic: object
    signal: float | None
    view: object
    values: dict


def raw_features(kind, score, base, cut, topic, signal, view):
    """Anonymous numeric measurements only. No approval flag is learned."""
    values = {
        "kind_" + kind: 1.0,
        "focus_" + (topic.focus if topic else "no"): 1.0,
        "raw": 0.5 + min(max(score, -3), 3) / 6,
        "harm": 0.5 + min(max(signal or 0.0, -3), 3) / 6,
        "base": base / 2.5,
        "which": float(score >= cut),
        "view_" + (view.channel if view else "none"): 1.0,
    }
    if topic:
        values.update({"a_" + k: v for k, v in topic.values.items() if v})
    if view:
        values.update({"w_" + k: v for k, v in view.values.items() if v})
    return values


def structure(values):
    return {k: v for k, v in values.items() if k.startswith(("a_", "w_", "view_"))}


def estimate(values, parameters):
    a, b = assertion_router.evaluate(values, *parameters)
    return 0.25 * a + 0.75 * b


def general(reading):
    from meeting_agent.studio import slot_weights

    return estimate(reading.values, slot_weights.FULL)


def corroborate(reading):
    from meeting_agent.studio import slot_weights

    return estimate(structure(reading.values), slot_weights.STRUCTURE)


def inspect(local, refs, text, kind, score, base, cut):
    pair = topic_router.inspect(local, refs, text)
    topic, signal = pair if pair else (None, None)
    view = slots.examine(local, refs, text)
    values = raw_features(kind, score, base, cut, topic, signal, view) if score is not None else {}
    return Reading(topic, signal, view, values)


def direct(channel, v):
    if channel == "denial" and v.get("high_denied_premise", 0) > 0.60:
        return True
    return channel == "split" and v.get("high_unequal", 0) > 0.15 and v.get("high_joint", 0) > 0.30


def sensitive(local, refs, text):
    """Cheap superset of the two contrasts which may bypass the score floor."""
    if any(r["id"] in refs and slots.NEGATIVE.match(slots.normalize(r["text"])) for r in local):
        return True
    if not slots.JOIN.search(slots.roles.norm(text)):
        return False
    _, line = support_policy.normalized(local, text)
    return any(len(slots.actors(part)[0]) >= 2 for _, _, part, _ in slots.signatures(line))


def needed(score, exception):
    return score is not None and (score >= MINIMUM or exception)


def contested_edge(score, channel, v, estimate, delta):
    return (
        score >= MINIMUM
        and channel == "link"
        and v.get("high_goal", 0) > 0
        and v.get("high_claimed_link", 0) > 0.03
        and (v.get("high_attribution", 0) > 0.05 or v.get("high_edge_weak", 0) > 0.72)
        and estimate >= 1.45 + delta
        and score > 0.45
    )


def decision(kind, score, cut, focus, signal, topic, channel, v, estimate, other, delta):
    """Select the narrowest applicable reason. A low rank cannot erase direct evidence."""
    if direct(channel, v):
        return "slot"
    if score < MINIMUM:
        return None
    if channel == "assignment" and score > 0.3 and estimate >= 0.8 + delta:
        return "slot"
    if (
        contested_edge(score, channel, v, estimate, delta)
        and other is not None
        and other >= 1.0 + delta
    ):
        return "slot"
    if (
        kind == "premise"
        and v.get("high_asked", 0) > 0.17
        and score > 1.0
        and estimate > 1.85 + delta
    ):
        return "original"
    if (
        (v.get("high_switch", 0) > 0.10 or v.get("high_other_action", 0) > 0.30)
        and v.get("high_attribution", 0) > 0.10
        and estimate >= 1.5 + delta
        and (signal or 0) > 1.0
    ):
        return "slot" if channel in ("actor", "split") else "original"
    if (
        focus == "voice"
        and topic.get("max_speaker", 0) > 0.25
        and (signal or 0) >= 1.45 + delta
        and channel == "voice"
    ):
        return "slot"
    # Preserve a corroborated earlier veto. For claimed intent or evidence
    # outside the citations, one respondent's narrative can span many
    # sentences. Require stronger evidence before acting on that alone.
    if score >= 1.25 + delta and (v.get("authors", 0) > 0.20 or kind not in ("outside", "purpose")):
        if score >= cut or (
            focus != "no" and topic_router.decide(kind, score, focus, topic, signal, 0.0)
        ):
            return "original"
    if estimate < LIMIT + delta:
        return None
    if score >= cut:
        return "original"
    if v.get("strength", 0) > 0.6 and channel not in ("outside", "premise"):
        return "slot"
    if (signal or 0) > 1.65 and score >= 1 and kind != "outside":
        return "original"
    return None


def only_direct(score):
    return score is not None and score < MINIMUM


def should_confirm(score, channel, v, estimate, delta):
    return contested_edge(score, channel, v, estimate, delta)


def inspect_decision(kind, score, cut, reading, delta):
    topic, view = reading.topic, reading.view
    focus, first = (topic.focus, topic.values) if topic else ("no", {})
    label, f = (view.channel, view.values) if view else ("none", {})
    estimate = general(reading)
    second = corroborate(reading) if should_confirm(score, label, f, estimate, delta) else None
    return decision(
        kind, score, cut, focus, reading.signal, first, label, f, estimate, second, delta
    )


def explain(view, strict):
    code, detail = REASONS[view.channel]
    return code, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="participant" if code == "exchange_speaker" else "joint",
            detail=detail,
        ),
        review_evidence=view.points,
    )


def review(local, refs, text, existing, *, mode, strict, kind, assessment, rank, gap):
    base = context_route.cut("targeted", kind, text, refs, assessment.values)
    exception = sensitive(local, refs, text)
    # The first evidence score is an upper bound on the combined score.
    floor = -1000.0 if exception else probe_policy.LOWEST
    score = rank(local, refs, text, assessment, floor)
    _, cut, prior = probe_policy.choose(
        local, refs, text, assessment, kind, base, lambda *_: score, gap
    )
    verdict = None
    if only_direct(score):
        if (
            exception
            and (view := slots.examine(local, refs, text))
            and direct(view.channel, view.values)
        ):
            return explain(view, strict)
    elif needed(score, exception):
        reading = inspect(local, refs, text, kind, score, base, cut)
        if score is not None:
            verdict = inspect_decision(kind, score, cut, reading, PROFILE[mode])
            if verdict == "slot":
                return explain(reading.view, strict)
    if score is None:
        return existing
    if verdict == "original":
        return probe_policy.explain(
            predicate_review.locating(kind, assessment.points, strict, "withhold"), prior
        )
    if score >= cut - gap and not existing:
        return probe_policy.explain(
            predicate_review.locating(kind, assessment.points, strict, "remind"), prior
        )
    return existing
