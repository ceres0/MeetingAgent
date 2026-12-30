"""Match a veto to a local explanation. The numeric rank alone never hides a sentence."""

from math import fsum

from meeting_agent.studio import clause_trace, proposition

# Immutable module constants for an offline ablation, not request fields.
GUARD = "reconciled"


def adjudicated():
    return GUARD in ("reconciled", "considered", "guarded_review")


def paired():
    return adjudicated() or GUARD in ("compared", "measured", "reserved_pair")


def traced():
    return paired() or GUARD in ("traced", "careful_trace", "narrow_trace")


def guided():
    return traced() or GUARD in ("grounded", "corroborated_topic", "cautious_topic")


def contextual():
    return guided() or GUARD in ("targeted", "corroborated", "conservative_review")


def probed():
    return contextual() or GUARD in ("investigate", "corroborate", "precise_review")


def ownership():
    return probed() or GUARD in ("attributed", "deliberate", "limited")


# Set once in the packaged build. Never accept a mode in the user payload.
RECOVER = ownership()


def chained():
    return ownership() or GUARD in (
        "linked",
        "guarded",
        "sparse",
        "confirming",
        "tempered",
        "reserved",
    )


def routed():
    return GUARD in ("responsive", "cautious", "restricted")


def scoped():
    return GUARD in ("contextual", "careful", "narrow")


def uses_alignment():
    return GUARD in ("adaptive", "prudent", "precise")


EXPLAIN = {
    "agency": (
        "exchange_speaker",
        "原话记录了一项变化，改述把它写成了某一方主动采取的措施。请核对谁能控制这项变化。",
    ),
    "address": (
        "exchange_speaker",
        "问题里称呼了这位人士，答复中没有找到相同署名。请先核对实际发言人。",
    ),
    "assignment": (
        "exchange_speaker",
        "原话涉及多方承诺或交付。请核对是哪一方提出行动，又由谁接收。",
    ),
    "speaker": (
        "exchange_speaker",
        "限定到所写的发言人后，主要依据落在另一人名下。请核对表态归属。",
    ),
    "credit": (
        "exchange_credit",
        "一项具体陈述的主要依据出现在引用之外。邻近原话不会自动补为引用。",
    ),
    "premise": (
        "exchange_position",
        "移除提问中的设想后，未找到支持这项表态的充分依据。请核对答复原话。",
    ),
    "goal": (
        "exchange_join",
        "原话可以定位到做法。请核对所写目的或结果是否来自提问、推测或另一项工作。",
    ),
    "link": ("exchange_join", "两项内容有各自的出处。请检查原话中是否还有把它们联系起来的解释。"),
}


def evidence(channel, f):
    """First screen requires a localized contrast and explicit role or action."""
    if channel not in EXPLAIN or f.get("reported") or f.get("confirmed"):
        return False
    if channel == "premise":
        return f.get("action_question", 0) > 0.18 or f.get("depends", 0) > 0.42
    if channel == "goal":
        return bool(f.get("new_target", 0) > 0.28 or f.get("goal_in_question") or f.get("new_link"))
    if channel == "link":
        return bool(
            f.get("dispersed", 0) > 0.20 or f.get("new_link") or f.get("together_gap", 0) > 0.33
        )
    return True


def direct(channel, f):
    """Corroborated tests available without the fitted ranker."""
    if f.get("reported") or f.get("confirmed"):
        return False
    if channel in ("address", "agency"):
        return True
    if channel == "assignment":
        return bool(f.get("inbound"))
    if channel == "premise":
        return f.get("declared_premise", 0) >= 0.20 or bool(f.get("deferred_action"))
    if channel != "goal" or not f.get("new_link"):
        return False
    if f.get("goal_in_question", 0) >= 0.32 and f.get("new_target", 0) >= 0.22:
        return True
    return bool(
        f.get("purpose")
        and f.get("new_target", 0) > 0.6
        and f.get("joint", 0) < 0.35
        and not f.get("qualified")
    )


def predict(f, weights):
    return weights["offset"] + fsum(weights.get(k, 0.0) * v for k, v in f.items())


def margin(f, banks):
    """A local veto must be endorsed after leaving out any one source panel."""
    return min(predict(f, v) for v in banks)


def choice(channel, f, mode, banks, cut):
    if mode == "off":
        return False
    if direct(channel, f):
        return True
    return bool(mode == "ranked" and evidence(channel, f) and margin(f, banks) >= cut)


def warning(issue, detail, proof):
    return issue, {
        "route": {"mode": "auto", "action": "remind", "check": "exchange", "detail": detail},
        "review_evidence": [proof.public()],
    }


def decide(local, refs, text, existing, *, mode, strict=False):
    from meeting_agent.studio.clause_weights import BANKS, CUT

    if mode == "off" or not 4 <= len(local) <= 25 or len(text) > 800 or not 1 <= len(refs) <= 5:
        return existing
    if len({v.get("part") for v in local}) != 1 or not set(refs) <= {t["id"] for t in local}:
        return existing
    if mode in ("adaptive", "prudent", "precise"):
        from meeting_agent.studio import support_policy

        return support_policy.review(local, refs, text, existing, mode=mode, strict=strict)
    if mode in ("aligned", "guarded", "only_proofs"):
        from meeting_agent.studio import assertion_router

        return assertion_router.review(local, refs, text, existing, mode=mode, strict=strict)
    if existing and existing[1]["route"]["action"] == "withhold":
        if strict:
            return existing
        proof = proposition.corroborate(existing, proposition.cited_rows(local, refs), text)
        if proof:
            return warning(
                existing[0],
                "局部原话保留了相关说法。请确认这是列举或复述，还是跨发言新增了联系。",
                proof,
            )
        return existing
    f, lead = clause_trace.inspect(local, refs, text)
    if not lead or not choice(lead.key, f, mode, BANKS, CUT):
        return existing
    code, detail = EXPLAIN[lead.key]
    route = {
        "action": "withhold",
        "mode": "strict" if strict else "auto",
        "check": "participant" if code == "exchange_speaker" else "joint",
        "detail": detail,
    }
    return code, {"route": route, "review_evidence": list(lead.points)}
