"""Bind attribution, action and purpose to the original evidence.

The two fits have different objectives. One is for tightening a visibly
unsupported answer. The other is consulted only after local recovery tests
succeed. The runtime never observes a grade or requests another completion.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import (
    assertion_router,
    predicate_pairs,
    predicate_path,
    predicate_relief,
    support_alignment,
    support_conflicts,
)
from meeting_agent.studio import (
    support_policy as prior,
)

MODES = ("contextual", "careful", "narrow")
FAMILIES = ("voice", "summary", "purpose", "outside", "edge", "role", "premise", "fragment")
TOPIC = re.compile(
    r"(?:各方|多位|与会者|会议|大家|各方代表|多人|众人|各位)(?:提到|提及|谈到|讨论|指出|提了)"
)
EXPLANATIONS = {
    "voice": ("exchange_speaker", "请核对原话由谁说出，也要区分说话人和被称呼的人。"),
    "summary": (
        "exchange_speaker",
        "请按发言人逐项确认意见。有人讨论过某事，不能据此断定各方已同意。",
    ),
    "purpose": (
        "exchange_join",
        "原话能同时支持这个做法和所述目的吗？请查明目标和结果是否属于同一件事。",
    ),
    "outside": assertion_router.DESCRIPTIONS["gap"],
    "edge": assertion_router.DESCRIPTIONS["edge"],
    "role": (
        "exchange_speaker",
        "请核对谁提出、谁执行，以及行动针对谁。不要将不同对象的做法归给同一方。",
    ),
    "premise": assertion_router.DESCRIPTIONS["assumption"],
    "fragment": (
        "exchange_credit",
        "请对照标出的部分，逐句确认原话能支持完整改述，尤其是前提和行动对象。",
    ),
}


@dataclass(frozen=True)
class Comparison:
    values: dict
    points: list
    topic: bool


def bounded(turns, refs, claim):
    return (
        4 <= len(turns) <= 25
        and 1 <= len(refs) <= 5
        and len(set(refs)) == len(refs)
        and len(claim) <= 800
        and len({t.get("part") for t in turns}) == 1
        and set(refs) <= {t["id"] for t in turns}
        and all(len(t["text"]) <= 1000 for t in turns)
        and sum(len(t["text"]) for t in turns) <= 7200
    )


def extract(local, refs, text):
    if not bounded(local, refs, text):
        return None
    rows, claim = prior.normalized(local, text)
    f, marks, _ = assertion_router.observations(rows, refs, claim)
    x, specific = support_alignment.measure(rows, refs, claim)
    p, spans = predicate_path.measure(rows, refs, claim)
    if not p or not spans or not any(m["cited"] for m in spans):
        return None
    info = {k: round(float(z), 6) for k, z in f.items() if z}
    for prefix, part in (("x_", x), ("p_", p)):
        for k, z in part.items():
            if z:
                info[prefix + k] = round(float(z), 6)
    if marks and any(m["cited"] for m in marks) and f.get("two_sources"):
        spans = marks
    elif specific and any(m["cited"] for m in specific) and x.get("outside", 0) > 0.4:
        spans = specific
    return Comparison(info, spans, bool(TOPIC.search(text)))


def route(f, topic):
    """A span-local discrepancy is a precondition for statistical escalation."""

    def signal(*keys):
        return max(f.get(key, 0.0) for key in keys)

    if signal("x_unknown_label", "x_unquoted_identity", "x_lost_speaker", "p_speaker") > 0.12:
        return "voice"
    if f.get("x_asking"):
        return None
    if topic or f.get("x_many_authors", 0) >= 0.5:
        return "summary"
    if (
        signal("x_inferred", "p_added_goal", "p_added_causal", "novel_purpose", "x_cross_target")
        and signal("purpose", "h_purpose", "x_inferred", "p_added_causal", "p_added_goal")
        and not signal("typed_assignment", "misplaced", "h_actor_gap")
    ):
        return "purpose"
    if signal("x_outside", "p_uncited") >= 0.28:
        return "outside"
    if signal(
        "x_inferred",
        "x_cross_target",
        "novel_purpose",
        "p_added_goal",
        "p_added_causal",
        "novel_origin",
        "trace_goal",
        "trace_link",
    ):
        return "edge"
    if (
        signal(
            "x_exclusive_terms",
            "typed_assignment",
            "h_addressee",
            "trace_agency",
            "p_role_clash",
            "p_role_loss",
            "misplaced",
            "novel_duty",
            "h_event_as_action",
            "p_added_role",
        )
        > 0.12
    ):
        return "role"
    if (
        signal(
            "x_assumed_action",
            "p_added_stage",
            "p_nonquestion",
            "p_lost_condition",
            "h_deferred_action",
            "x_asks",
            "p_added_neg",
            "p_lost_intent",
        )
        > 0.15
    ):
        return "premise"
    if (
        signal(
            "p_uncertain",
            "p_path_loss",
            "p_added_speech",
            "p_added_proposal",
            "p_lost_neg",
            "x_relation_gap",
            "p_different",
            "x_mean_outside",
        )
        > 0.20
    ):
        return "fragment"
    return None


def score(values, *, releasing=False):
    from meeting_agent.studio import predicate_weights as trained

    model = trained.RETAIN if releasing else trained.CHECK
    linear, forest = assertion_router.evaluate(values, *model)
    return 0.75 * forest + 0.25 * linear


def locating(family, spans, strict, action):
    code, detail = EXPLANATIONS[family]
    return code, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action=action,
            check="participant" if family in ("role", "voice", "summary") else "joint",
            detail=detail,
        ),
        review_evidence=spans,
    )


def recovery(local, refs, text, issue, result):
    from meeting_agent.studio.predicate_weights import RELEASE

    if not predicate_relief.permits(issue, local, refs, text, result.values):
        return None
    if score(result.values, releasing=True) >= RELEASE:
        return None
    anchor = next(p for p in result.points if p["cited"])
    return issue, dict(
        route=dict(
            mode="auto",
            action="remind",
            check="exchange",
            detail="改述能对应到标出的发言，仍需确认原话中的条件、意向和范围。",
        ),
        review_evidence=[anchor],
    )


def marked_pair(check, strict):
    kind, points = check
    message = {
        "stage": "请核对原话中的待办阶段。上线或测试结束并不等于验收、批准或其他环节已经完成。",
        "target": "请核对同一行动的用途或接收方。原话中与此动作对应的对象不同。",
        "purpose": "这两项工作在原话中并列出现。请确认一项是否真是另一项的目标。",
    }[kind]
    route = dict(
        mode="strict" if strict else "auto",
        action="withhold" if strict or kind == "stage" else "remind",
        check="joint",
        detail=message,
    )
    return ("exchange_position" if kind == "stage" else "exchange_join"), dict(
        route=route, review_evidence=points
    )


def review(local, refs, text, existing, *, mode, strict, permit_release=True):
    from meeting_agent.studio.predicate_weights import CUTS

    held = existing and existing[1]["route"]["action"] == "withhold"
    if held and (strict or not permit_release):
        return existing
    if not bounded(local, refs, text):
        return existing
    if conflict := support_conflicts.contrast(local, refs, text):
        return existing if held else locating("role", conflict, strict, "withhold")
    pair = predicate_pairs.contrast(local, refs, text)
    if pair:
        if held:
            return existing
        if strict or pair[0] == "stage":
            return marked_pair(pair, strict)
        existing = existing or marked_pair(pair, strict)
    if held:
        # Keep the previous narrow, positive-evidence proofs. All other
        # stops must independently qualify for a second local reading.
        allowed = prior.review(local, refs, text, existing, mode="adaptive", strict=False)
        if allowed and allowed[1]["route"]["action"] == "remind":
            return allowed
        if existing[0] not in ("exchange_join", "exchange_condition"):
            return existing
    evaluated = extract(local, refs, text)
    if not evaluated:
        return existing
    f = evaluated.values
    if f.get("two_sources"):
        return existing if held else locating("edge", evaluated.points, strict, "withhold")
    if held:
        return recovery(local, refs, text, existing[0], evaluated) or existing
    kind = route(f, evaluated.topic)
    if not kind:
        return existing
    gap = score(f) - CUTS[mode][kind]
    if gap >= 0:
        return locating(kind, evaluated.points, strict, "withhold")
    if gap >= -0.45 and not existing:
        return locating(kind, evaluated.points, strict, "remind")
    return existing


def modality(local, refs, text, secondary):
    if (
        not bounded(local, refs, text)
        or support_conflicts.contrast(local, refs, text)
        or predicate_pairs.contrast(local, refs, text)
    ):
        return None
    also = secondary and secondary[1]["route"]["action"] == "withhold"
    if also and secondary[0] != "exchange_join":
        return None
    result = extract(local, refs, text)
    if not result or (
        also
        and (result.values.get("p_path", 0) < 0.80 or result.values.get("x_subsequence", 0) < 0.93)
    ):
        return None
    return recovery(local, refs, text, "modality", result)
