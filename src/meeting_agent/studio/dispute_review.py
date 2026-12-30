"""Review an ambiguous veto on its actual evidence, not on a model confidence alone.

Only a normal draft answer may be returned for human confirmation. The
original statement is unchanged and retains a warning with a specific
utterance. None of these functions can re-enable a failed numeric or
source check, change a decision record or ask a generator to try again.
"""

from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import claim_coverage, dispute_sense, premise_map, role_dispute

PREVIOUS = {"reconciled": "compared", "considered": "measured", "guarded_review": "reserved_pair"}
LEVELS = {"reconciled": 0.54, "considered": 0.50, "guarded_review": 0.46}
SOFT = {"exchange_join", "exchange_condition", "exchange_credit"}
WORDS = {"modality", "polarity", "condition"}

EXPLANATION = {
    "purpose": (
        "exchange_join",
        "提问含有这项用途或结果。引用的答复能对上做法，请再核实是否也确认了两者的联系。",
    ),
    "appended": ("exchange_join", "原话中的行动有出处，但短答未说明新增的目的。请核对这项动机。"),
    "duty": ("exchange_speaker", "有人说明了工作内容。请核实是否还有明确的分工或履职要求。"),
    "discourse": ("exchange_speaker", "发言人介绍了这件事。请区分当场说明和被分配的职责。"),
    "recipient": (
        "exchange_speaker",
        "有人对这家机构或团队提出了期望。请核实对方是否也表态接受，或已经付诸行动。",
    ),
    "shared": (
        "exchange_speaker",
        "原话区分了一方主导的工作和多方协作的工作。请核实每个列举项目的责任方。",
    ),
    "member": (
        "exchange_speaker",
        "原话列出了职责范围，但没有对上改述中的所有工作。请单独核实每项分工。",
    ),
}
CAUTION = {
    "exchange_credit": "已引的回答也有相关依据。请核实关键内容是否还依赖未引用的发言。",
    "exchange_condition": "主要说法在同一答复中有依据，请再确认原话中限制它成立的前提。",
    "exchange_join": "相关发言能对上多处细节，请再核实措施和结果之间的关系。两者先后出现并不能证明因果。",
    "avoid": "原话和改述都提到了应避免的情况。请核实这是意愿、前提还是已经发生的事实。",
    "scope": "在这处原话中找到了同一前提，请核实条件是否保留完整。",
    "signed": "可在所署发言人的答复中定位到相关内容。请按对应位置复核每个细节，尤其注意引用范围。",
    "means": "这里的“通过”可能是在介绍方法。请核实是否仍属建议或假设，尤其注意有无批准或完成的表述。",
}


@dataclass(frozen=True)
class Review:
    form: str
    evidence: dict
    proof: tuple


def margin(values):
    from meeting_agent.studio.dispute_weights import EVIDENCE

    return round(EVIDENCE["offset"] + fsum(v * EVIDENCE.get(k, 0.0) for k, v in values.items()), 6)


def priority(v):
    direct = v.get("match_avg_direct", 0.0)
    loss = v.get("match_avg_unmatched", 0.0)
    found = v.get("match_avg_answer", 0.0)
    return 0.7 * (direct - 0.3 * loss) + 0.3 * found


def decision(item, level, score):
    v, form = item.evidence, item.form
    if form == "signed":
        return score <= 0.45
    if form in ("scope", "avoid"):
        return score <= 1.30
    if form == "means":
        return score < 1.25
    return score <= 1.5 and priority(v) - 0.06 * max(-1.5, score) >= level


def needed(item, level):
    if item.form not in SOFT:
        return True
    # A large margin cannot make up for missing anchors. Bound its influence.
    return priority(item.evidence) + 0.09 >= level


def choose(item, level):
    if not needed(item, level):
        return False
    return decision(item, level, margin(item.evidence))


def read(local, refs, text, form):
    from meeting_agent.studio import proposition

    bridge = None
    if form == "exchange_join":
        bridge = dispute_sense.method_support(local, refs, text)
        if not bridge:
            return None
    if form == "exchange_condition":
        from meeting_agent.studio import meaning

        if not meaning._COND.search(meaning.clean(text)):
            return None
    if form == "means" or form in SOFT:
        from meeting_agent.studio import support_policy

        speakers = {
            (u.get("speaker") or "").strip()
            for u in local
            if u["id"] in refs and not proposition.is_question(u)
        }
        # A generic company, answer desk or chair may represent several
        # different people, even if the label repeats without change.
        if not speakers or "" in speakers or speakers & support_policy.ROLE:
            return None
        if len(speakers) > 1:
            if form != "means":
                return None
            bridge = dispute_sense.declared_goal(local, refs, text)
            if not bridge:
                return None
        if (
            form == "means"
            and len(speakers) == 1
            and sum(u.get("speaker") in speakers for u in local) < 2
        ):
            return None
    matches = claim_coverage.profile(local, refs, text)
    if not matches:
        return None
    v = matches.features
    if v.get("match_hi_unassigned") or not any(p["cited"] for p in matches.marks):
        return None
    # The high-risk reading must not become correct only by admitting another
    # speaker, an uncited statement or an extra connection across sentences.
    if form in SOFT:
        if (
            v.get("match_hi_off_topic")
            or v.get("match_hi_role_gain")
            or v.get("match_hi_link_drift")
            or v.get("match_hi_question_gain", 0.0) > (0.25 if form == "exchange_credit" else 0.2)
        ):
            return None
    elif form == "means":
        if (
            v.get("match_hi_question_gain", 0.0) > 0.15
            or v.get("match_hi_off_topic", 0.0) > 0.15
            or v.get("match_avg_direct", 0.0) < 0.60
            or v.get("match_hi_role_gain")
            or v.get("match_hi_link_drift")
        ):
            return None
    elif form not in ("scope", "avoid") or v.get("match_avg_direct", 0.0) < 0.53:
        return None
    profile = premise_map.compare(local, refs, text)
    if not profile:
        return None
    facts = profile.values
    if form == "means" and (
        facts.get("speaker_missing") or (facts.get("claim_fixed") and not facts.get("source_fixed"))
    ):
        return None
    if form == "exchange_credit" and not facts.get("correct_name"):
        return None
    if (
        form == "exchange_credit"
        and facts.get("correct_name")
        and v.get("match_avg_direct", 0.0) >= 0.55
        and v.get("match_avg_unmatched", 0.0) <= 0.32
    ):
        form = "signed"
    proof = tuple(p for p in matches.marks if p["cited"])
    if bridge:
        proof = (bridge,) + tuple(p for p in proof if p != bridge)[:2]
    return Review(form, facts | v, proof)


def permit(local, refs, text, issue, form, mode):
    item = read(local, refs, text, form)
    if not item or not choose(item, LEVELS[mode]):
        return None
    return issue, dict(
        route=dict(mode="auto", action="remind", check="exchange", detail=CAUTION[form]),
        review_evidence=list(item.proof),
    )


def revisit(local, refs, text, issue, secondary, mode):
    if issue not in WORDS:
        return None
    if (
        secondary
        and secondary[1]["route"]["action"] == "withhold"
        and secondary[0] not in ("exchange_join", "exchange_position")
    ):
        return None
    cited = [u["text"] for u in local if u["id"] in refs]
    form = dispute_sense.reformulate(issue, text, cited)
    if not form:
        return None
    from meeting_agent.studio import relation_witness

    if role_dispute.dispute(local, refs, text) or relation_witness.find(local, refs, text):
        return None
    return permit(local, refs, text, issue, form, mode)


def protect(local, refs, text):
    # Re-run the independent checks. An earlier soft veto can have masked
    # their result inside the original short-circuit path.
    from meeting_agent.studio import (
        byline_check,
        claim_resolution,
        event_check,
        organization_check,
        ownership_review,
        relation_witness,
        responsibility_table,
        speech_scope,
    )

    for verify in (
        speech_scope.amount_policy,
        responsibility_table.check,
        byline_check.direct,
        ownership_review.additional,
        organization_check.conflict,
    ):
        if verify(local, refs, text, False):
            return True
    if event_check.contrast(local, refs, text) or relation_witness.find(local, refs, text):
        return True
    extra = claim_resolution.direct(local, refs, text, False)
    return bool(extra and extra[1]["route"]["action"] == "withhold")


def resolve(local, refs, text, action, mode, *, strict, permit_release):
    from meeting_agent.studio import predicate_review

    if not predicate_review.bounded(local, refs, text) or len(text) > 360:
        return action
    held = bool(action and action[1]["route"]["action"] == "withhold")
    if held and (strict or not permit_release or action[0] not in SOFT):
        return action
    found = role_dispute.dispute(local, refs, text)
    if found:
        if held or (found.kind == "discourse" and action):
            return action
        code, detail = EXPLANATION[found.kind]
        return code, dict(
            route=dict(
                mode="strict" if strict else "auto",
                action="remind" if found.kind == "discourse" else "withhold",
                check="joint" if code == "exchange_join" else "participant",
                detail=detail,
            ),
            review_evidence=list(found.evidence),
        )
    if not held or protect(local, refs, text):
        return action
    return permit(local, refs, text, action[0], action[0], mode) or action
