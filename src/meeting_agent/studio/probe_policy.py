"""Use a cheap bound before requesting a second opinion about the evidence.

Only the comparisons left ambiguous by the earlier verifier are eligible.
The intervention never revives an item. It uses no additional completion,
network, or long-lived cache. The three settings are build-time policies.
"""

from meeting_agent.studio import assertion_router, support_probe

PROFILE = {"investigate": "attributed", "corroborate": "deliberate", "precise_review": "limited"}
FAMILIES = frozenset(("voice", "role", "purpose", "edge", "summary"))
LOWEST = 0.50


def margin(observations, weights):
    linear, trees = assertion_router.evaluate(observations, *weights)
    return 0.25 * linear + 0.75 * trees


def adjustment(f, confidence):
    """At most half a point, and never on confidence alone."""
    displaced = (
        f.get("max_owner_drop", 0) > 0.15
        or bool(f.get("max_owner_uncited"))
        or f.get("max_content_role", 0) > 0.32
    )
    disconnected = (
        f.get("max_edge_debt", 0) > 0.06
        or f.get("max_edge_author", 0) > 0.08
        or f.get("max_edge_bridge", 0) > 0.15
    )
    if confidence >= 1.70 and (displaced or disconnected):
        return 0.50
    if (
        confidence >= 1.20
        and f.get("max_edge_debt", 0) > 0.09
        and f.get("max_edge_strength", 0) > 0.30
    ):
        return 0.35
    return 0.0


def read(local, refs, text):
    from meeting_agent.studio import probe_weights

    review = support_probe.inspect(local, refs, text)
    if not review:
        return None
    change = adjustment(review.features, margin(review.features, probe_weights.PARAMETERS))
    return (change, review) if change else None


def applicable(kind):
    return kind in FAMILIES


def needed(support, base, gap):
    # The lowered cutoff cannot rescue a veto, nor even add a reminder
    # below the global lower bound. In the middle both outcomes matter.
    return support is not None and max(LOWEST, base - 0.50) - gap <= support < base


def choose(local, refs, text, assessment, kind, base, rank, gap):
    if not applicable(kind):
        return rank(local, refs, text, assessment, base), base, None
    minimum = max(LOWEST, base - 0.5)
    score = rank(local, refs, text, assessment, minimum)
    if needed(score, base, gap) and (result := read(local, refs, text)):
        change, report = result
        selected = max(LOWEST, base - change)
        changed = score is not None and (
            (score >= selected) != (score >= base)
            or (score >= selected - gap) != (score >= base - gap)
        )
        return score, selected, report if changed else None
    return score, base, None


def explain(decision, report):
    """Attach a paired witness only if the constraint changed the verdict."""
    if report is None:
        return decision
    code, fields = decision
    if (
        report.family == "edge"
        and len(report.evidence) == 2
        and all(p["cited"] for p in report.evidence)
    ):
        detail = (
            "分别能找到相似的原话，但把两句连成做法与结果时，依据变弱。请检查两处发言之间的解释。"
        )
        return "exchange_join", {
            **fields,
            "route": {**fields["route"], "detail": detail, "check": "joint"},
            "review_evidence": report.evidence,
        }
    if report.family == "owner" and len(report.evidence) == 2:
        return "exchange_speaker", {
            **fields,
            "route": {
                **fields["route"],
                "detail": "限定到这位发言人后，依据变弱。请核对这两处署名分别支持哪些内容。",
                "check": "participant",
            },
            "review_evidence": report.evidence,
        }
    return code, fields
