"""Adaptive verification on two views of exactly the same cited utterances."""

from meeting_agent.studio import (
    assertion_router,
    chain_relief,
    claim_chain,
    claim_sequence,
    event_check,
    event_roles,
)
from meeting_agent.studio import (
    claim_resolution as previous,
)
from meeting_agent.studio import (
    predicate_review as evidence,
)

MODES = ("linked", "guarded", "sparse")
NOTICE_GAP = 0.35
RECHECK = {"confirming": 1.25, "tempered": 1.5, "reserved": 1.75}


def score(values, *, path):
    from meeting_agent.studio import chain_weights

    weights = chain_weights.CHAIN if path else chain_weights.CLAUSES
    linear, trees = assertion_router.evaluate(values, *weights)
    return 0.24 * linear + 0.76 * trees


def recover(local, refs, text, issue):
    """Narrow evidence is necessary but not sufficient. Never lift a hard stop by rank."""
    if issue not in ("modality", "exchange_position", "polarity", "question", "commitment"):
        return None
    if not evidence.bounded(local, refs, text):
        return None
    analysis = claim_chain.measure(local, refs, text)
    proof = chain_relief.permit(local, refs, text, issue, analysis)
    if not proof:
        return None
    values = analysis[0] | {"flag_" + issue: 1.0}
    if score(values, path=True) >= 0:
        return None
    name, point = proof
    from meeting_agent.studio.clause_policy import warning

    return warning(issue, chain_relief.REASONS[name], point)


def revisit(local, refs, text, issue, secondary):
    if not evidence.bounded(local, refs, text):
        return None
    from meeting_agent.studio import clause_policy, ownership_review

    if clause_policy.traced():
        from meeting_agent.studio import responsibility_table

        if responsibility_table.check(local, refs, text, False):
            return None
    if clause_policy.guided():
        from meeting_agent.studio import quantity_limit

        if quantity_limit.assess(local, refs, text, False):
            return None
    if clause_policy.probed():
        from meeting_agent.studio import byline_check

        if byline_check.direct(local, refs, text, False):
            return None
    if clause_policy.ownership() and ownership_review.additional(local, refs, text, False):
        return None
    if clause_policy.contextual():
        from meeting_agent.studio import organization_check

        if organization_check.conflict(local, refs, text, False):
            return None
    if issue == "actor":
        if secondary and secondary[1]["route"]["action"] == "withhold":
            return None
        point = event_roles.passive(local, refs, text)
        if not point:
            return None
        from meeting_agent.studio.clause_policy import warning

        return warning(issue, "句子调整了委托方和受托方的语序。请按原话核对双方及委托内容。", point)
    if event_check.contrast(local, refs, text):
        return None
    if clause_policy.contextual():
        from meeting_agent.studio import qualification_review

        if proof := qualification_review.revisit(local, refs, text, issue, secondary):
            return proof
    if clause_policy.traced():
        from meeting_agent.studio import speech_scope

        if extra := speech_scope.reconsider(local, refs, text, issue, secondary):
            return extra
    if issue in ("modality", "condition", "polarity"):
        restored = previous.revisit(local, refs, text, issue, secondary)
        if restored:
            return restored
    blocked = bool(
        secondary
        and secondary[1]["route"]["action"] == "withhold"
        and not (issue == "question" and secondary[0] == "exchange_position")
    )
    if not blocked:
        result = recover(local, refs, text, issue)
        if result or not clause_policy.paired():
            return result
        from meeting_agent.studio import premise_policy

        if former := premise_policy.reconsider(local, refs, text, issue, secondary):
            return former

    # Only revisit a veto that survived all previously authorized checks.
    if clause_policy.adjudicated():
        from meeting_agent.studio import dispute_review

        return dispute_review.revisit(local, refs, text, issue, secondary, clause_policy.GUARD)
    return None


def rank(local, refs, text, assessment, threshold):
    first = claim_chain.measure(local, refs, text)
    if not first:
        return None
    upper = score(first[0], path=True)
    # A second view cannot improve the minimum. Skip it only when it
    # cannot change either a removal or a notice.
    if upper < threshold - NOTICE_GAP:
        return None
    matrix = claim_sequence.compare(local, refs, text)
    if not matrix:
        return None
    second = score(assessment.values | previous.pool(matrix), path=False)
    return min(upper, second)


def review(local, refs, text, existing, *, mode, strict, permit_release=True):
    from meeting_agent.studio import dispute_review, premise_policy

    if mode in dispute_review.LEVELS:
        action = review(
            local,
            refs,
            text,
            existing,
            mode=dispute_review.PREVIOUS[mode],
            strict=strict,
            permit_release=permit_release,
        )
        return dispute_review.resolve(
            local, refs, text, action, mode, strict=strict, permit_release=permit_release
        )
    paired = mode in premise_policy.VARIANTS
    result = _assess(
        local,
        refs,
        text,
        existing,
        mode=premise_policy.VARIANTS.get(mode, mode),
        strict=strict,
        permit_release=permit_release,
        paired=paired and not strict and permit_release,
    )
    # Keep every previous hard stop. The narrowly scoped reconsideration
    # below has its own checks. Do not challenge a released item twice.
    if not paired or (existing and existing[1]["route"]["action"] == "withhold"):
        return result
    return premise_policy.review(local, refs, text, result, mode, strict=strict)


def _assess(local, refs, text, existing, *, mode, strict, permit_release, paired):
    from meeting_agent.studio import slot_router

    traced = mode in slot_router.PROFILE
    if traced:
        from meeting_agent.studio import responsibility_table

        if proof := responsibility_table.check(local, refs, text, strict):
            return existing if existing and existing[1]["route"]["action"] == "withhold" else proof
    if not evidence.bounded(local, refs, text):
        return existing
    held = existing and existing[1]["route"]["action"] == "withhold"
    if held and (strict or not permit_release):
        return existing
    from meeting_agent.studio import (
        byline_check,
        context_route,
        ownership_review,
        probe_policy,
        speech_scope,
        topic_router,
    )

    guided = traced or mode in topic_router.PROFILE
    if guided:
        from meeting_agent.studio import quantity_limit

        limits = speech_scope.amount_policy if traced else quantity_limit.assess
        if amount := limits(local, refs, text, strict):
            return existing if held else amount
    targeted = guided or mode in context_route.PROFILE
    investigate = targeted or mode in probe_policy.PROFILE
    base = probe_policy.PROFILE.get(mode, mode)
    extended = targeted or base in ownership_review.PROFILE
    if targeted:
        from meeting_agent.studio import organization_check

        if conflict := organization_check.conflict(local, refs, text, strict):
            return existing if held else conflict
    if investigate and (conflict := byline_check.direct(local, refs, text, strict)):
        return existing if held else conflict
    if extended and (conflict := ownership_review.additional(local, refs, text, strict)):
        if (
            held
            or strict
            or not permit_release
            or not traced
            or not speech_scope.collaborative(local, refs, text, conflict)
        ):
            return existing if held else conflict
        code, note = conflict
        existing = existing or (
            code,
            {
                **note,
                "route": {
                    **note["route"],
                    "action": "remind",
                    "detail": "相邻答复提到相同产品或版本，可能在介绍同一机构。请按署名核对每项能力属于哪一方。",
                },
            },
        )
    if found := event_check.contrast(local, refs, text):
        return existing if held else event_check.mark(found, strict)
    if held:
        if targeted:
            from meeting_agent.studio import qualification_review, speaker_context

            if guided and (reviewed := speaker_context.reconsider(local, refs, text, existing)):
                return reviewed
            if notice := qualification_review.deferred(local, refs, text, existing):
                return notice
        result = previous.review(local, refs, text, existing, mode="responsive", strict=False)
        if result and result[1]["route"]["action"] == "remind":
            return result
        if existing[0] == "exchange_position":
            if approved := recover(local, refs, text, existing[0]):
                return approved
        if extended and (confirmed := ownership_review.restore(local, refs, text, existing)):
            return confirmed
        if mode in RECHECK or extended:
            from meeting_agent.studio import evidence_appeal

            result = evidence_appeal.reconsider(local, refs, text, existing)
            if paired and result is None and existing[0] == "exchange_condition":
                from meeting_agent.studio import premise_policy

                result = premise_policy.reconsider(local, refs, text, existing[0], None)
            return result or existing
        return existing
    hint = previous.direct(local, refs, text, strict)
    if hint and hint[1]["route"]["action"] == "withhold":
        return hint
    existing = existing or hint
    assessment = evidence.extract(local, refs, text)
    if not assessment:
        return existing
    if assessment.values.get("two_sources"):
        return evidence.locating("edge", assessment.points, strict, "withhold")
    kind = evidence.route(assessment.values, assessment.topic)
    if not kind:
        return existing
    if guided:
        router = slot_router if traced else topic_router
        return router.review(
            local,
            refs,
            text,
            existing,
            mode=mode,
            strict=strict,
            kind=kind,
            assessment=assessment,
            rank=rank,
            gap=NOTICE_GAP,
        )

    from meeting_agent.studio.chain_weights import CUTS

    if targeted:
        threshold = context_route.cut(mode, kind, text, refs, assessment.values)
    elif extended:
        threshold = ownership_review.cut(base, kind, text, refs, assessment.values)
    else:
        threshold = RECHECK[mode] if mode in RECHECK else CUTS[mode][kind]
    report = None
    if investigate:
        support, threshold, report = probe_policy.choose(
            local, refs, text, assessment, kind, threshold, rank, NOTICE_GAP
        )
    else:
        support = rank(local, refs, text, assessment, threshold)
    if support is None:
        return existing
    if support >= threshold:
        return probe_policy.explain(
            evidence.locating(kind, assessment.points, strict, "withhold"), report
        )
    if support >= threshold - NOTICE_GAP and not existing:
        return probe_policy.explain(
            evidence.locating(kind, assessment.points, strict, "remind"), report
        )
    return existing
