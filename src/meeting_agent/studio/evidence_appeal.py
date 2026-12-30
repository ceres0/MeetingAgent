"""Revisit localized alignment warnings using the original citations only.

Removing the advisory, introducing an external quote or asserting that a draft is
true are not possible outcomes of a second reading. The old issue, message and
evidence positions are preserved. This applies only to draft answers.
"""

import re

from meeting_agent.studio import (
    assertion_paths,
    chain_relief,
    claim_chain,
    claim_limits,
    claim_resolution,
    claim_sequence,
    clause_trace,
    meaning,
    participant_evidence,
    path_review,
    predicate_relief,
    predicate_review,
    support_policy,
)

SOFT = {
    "exchange_speaker": {"misplaced"},
    "exchange_position": {"question"},
    "exchange_join": {"apart", "bridge", "replacement"},
}
LIMIT = re.compile(
    "将会|所有|全球|全部|显著|大多数|大部分|多半|尚未|从未|承担|负责|确定|决定|反对|执行|拒绝|未必|不必|记录有误"
)
ADVICE = re.compile(r"建议|应该|应(?=选择|采用|注意|考虑|支持|优先|重视|关注|加强|加快)")
POSSIBLE = re.compile(r"可能|或许|是否|询问|有无")


def eligible(text):
    return not any(
        rx.search(text)
        for rx in (
            claim_resolution.PROTECTED,
            claim_resolution.BARRIER,
            chain_relief.SENSITIVE,
            assertion_paths.DUTY,
            participant_evidence.DECIDE,
            predicate_relief.QUOTES,
            meaning._DONE,
            claim_sequence.COUNT,
            LIMIT,
        )
    )


def identified(rows, refs, statement, trail):
    """A non-empty named block must win against every competing cited voice."""
    roles = {
        participant_evidence.norm(t.get("speaker") or "").strip() for t in rows if t["id"] in refs
    }
    if not all(roles):
        return False
    parts = list(claim_chain.pieces(statement))
    names = set().union(*(p.names for p in parts))
    if not parts:
        return False
    if not names:
        if len(refs) == 1:
            return True
        if (
            len(roles) < 2
            or meaning._CAUSE_CUE.search(statement)
            or not ADVICE.search(statement)
            or not trail
        ):
            return False
        # Aggregate advice is eligible only when a single author also
        # supports all the parts and actually offers a recommendation.
        return len({u.who for u in trail}) == 1 and any(
            t["id"] in refs
            and participant_evidence.norm(t["speaker"]) == trail[0].who
            and ADVICE.search(t["text"])
            for t in rows
        )
    if names != roles or any(len(p.names) > 1 for p in parts):
        return False
    if len(names) == 1:
        return True
    if any(not p.names for p in parts):
        return False
    nodes = [u for u in claim_chain.sentences(rows, refs) if u.cited and not u.asking]
    for who in names:
        here = []
        rival = []
        for part in parts:
            if who not in part.names:
                continue
            pairs = claim_sequence.features(part.body)
            costs = [(u.who == who, claim_chain.similarity(part.body, u, pairs)) for u in nodes]
            here.append(max((s for ok, s in costs if ok), default=0.0))
            rival.append(max((s for ok, s in costs if not ok), default=0.0))
        if sum(here) < max(0.30 * len(here), sum(rival) + 0.10 * len(here)):
            return False
        if any(b - a > 0.22 for a, b in zip(here, rival, strict=True)):
            return False
    return True


def supported(lead, sources, statement, f, v):
    text = "。".join(sources)
    if any(
        f.get(k)
        for k in (
            "x_unknown_label",
            "x_lost_speaker",
            "x_unquoted_identity",
            "two_sources",
            "top_number_conflict",
        )
    ):
        return False
    if (
        f.get("p_role_clash", 0) > 0.25
        or f.get("x_outside", 0) > 0.2
        or v.get("chain_avg_voice_cost", 0) > 0.1
    ):
        return False
    if v.get("chain_avg_similarity", 0) < 0.40:
        return False
    if lead == "question":
        if len(sources) != 1 or not re.search("[？?]", text):
            return False
        if statement.endswith(("？", "?")):
            return f.get("x_local_average", 0) >= 0.8
        # A full stop elsewhere in the turn cannot turn a question into
        # an assertion. Demand an overlapping declarative statement too.
        topic = claim_sequence.features(statement)
        grounded = any(
            q[0].endswith(("。", "!", "！"))
            and not assertion_paths.CONFLICT.search(q[0])
            and bool(topic & claim_sequence.features(q[0]))
            for q in claim_chain.SENTENCE.finditer(text)
        )
        return bool(
            f.get("x_reported")
            and POSSIBLE.search(statement)
            and grounded
            and f.get("x_local_average", 0) >= 0.35
            and not meaning._CAUSE_ADDED.search(statement)
        )
    if len(text) < 160 or f.get("x_local_average", 0) < 0.50 or f.get("x_support_floor", 0) < 0.2:
        return False
    if meaning._CAUSE_CUE.search(statement) and not (
        meaning._CAUSE_CUE.search(text)
        or (clause_trace.MEDIUM.search(text) and clause_trace.CHANGE.search(text))
    ):
        return False
    return True


def reconsider(local, refs, text, existing):
    from meeting_agent.studio.chain_review import score

    if not predicate_review.bounded(local, refs, text):
        return None
    code, fields = existing
    if fields["route"]["mode"] != "auto" or fields["route"]["action"] != "withhold":
        return None
    if code not in SOFT or not eligible(text) or not fields.get("review_evidence"):
        return None
    step = path_review.decide(local, refs, text)
    if (
        not step
        or not step[1]
        or not any(p.get("cited") and p.get("ref") in refs for p in fields["review_evidence"])
    ):
        return None
    lead = getattr(step[0], "kind", None) or getattr(step[0], "name", None)
    if lead not in SOFT[code]:
        return None
    if lead == "misplaced" and len({t.get("speaker") for t in local if t["id"] in refs}) < 2:
        return None
    if claim_limits.moved_period(local, refs, text):
        return None
    direct = claim_resolution.direct(local, refs, text, False)
    if direct and direct[1]["route"]["action"] == "withhold":
        return None
    # Cheap exclusions first. Never treat the score of the holding rule
    # as an independent second opinion about the same warning.
    check = predicate_review.extract(local, refs, text)
    path = claim_chain.measure(local, refs, text)
    if not check or not path:
        return None
    v, trail, _ = path
    rows, statement = support_policy.normalized(local, text)
    if not identified(rows, refs, statement, trail):
        return None
    sources = [t["text"] for t in rows if t["id"] in refs]
    if not supported(lead, sources, statement, check.values, v):
        return None
    units = claim_sequence.compare(local, refs, text)
    if not units:
        return None
    f = check.values | claim_resolution.pool(units)
    if f.get("top_number_conflict"):
        return None
    a, b = score(v, path=True), score(f, path=False)
    # At least one view must be low and neither can signal a strong veto.
    if min(a, b) >= 1.6 or max(a, b) >= 2.0:
        return None
    return code, {**fields, "route": {**fields["route"], "action": "remind"}}
