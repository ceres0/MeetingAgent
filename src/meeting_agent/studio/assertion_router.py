"""Adaptive local review. Generic alignment features and supporting text stay separate.

Activated only for bounded, validated question answering. Raw text is never a
model feature. Numeric validation, corrections and optional NLI have precedence.
"""

from math import fsum

from meeting_agent.studio import (
    assertion_join,
    assertion_paths,
    assertion_proofs,
    clause_policy,
    clause_trace,
)

ROUTES = ("aligned", "guarded", "only_proofs")
DESCRIPTIONS = {
    "owner": (
        "exchange_speaker",
        "请对照发言归属、行动方和承接对象。提问、转述或请人汇报并不一定代表接下了任务。",
    ),
    "edge": (
        "exchange_join",
        "请检查两处发言之间是否有相同的手段、目的或影响。分别谈及两件事不足以确定联系。",
    ),
    "gap": ("exchange_credit", "改述可能把未引用的内容带入了结论。请核对目前引用能否支持整句。"),
    "assumption": (
        "exchange_position",
        "区分提问方的设想与实际答复，请确认原话保留了范围、前提和不确定性。",
    ),
}


def branch(features):
    # These identify which evidence needs inspection, not the safety label.
    if any(
        features.get(k)
        for k in (
            "typed_assignment",
            "novel_duty",
            "misplaced",
            "trace_speaker",
            "trace_assignment",
            "trace_address",
            "trace_agency",
        )
    ):
        return "owner"
    if (
        features.get("trace_goal")
        or features.get("trace_link")
        or features.get("jump")
        or (features.get("unmarked") and features.get("novel_purpose"))
    ):
        return "edge"
    if features.get("trace_premise") or features.get("only_questions") or features.get("stated"):
        return "assumption"
    if (
        features.get("trace_credit")
        or features.get("peak_uncited", 0) > 0.2
        or features.get("peak_better", 0) > 0.2
    ):
        return "gap"
    return None


def observations(local, refs, text):
    alignment, marks = assertion_paths.measure(local, refs, text)
    if not alignment or alignment.get("literal"):
        return {}, [], False
    detail, lead = clause_trace.inspect(local, refs, text)
    f = alignment | {"h_" + k: v for k, v in detail.items()}
    if lead and lead.key != "fragment":
        f["trace_" + lead.key] = 1.0
    explicit = (
        lead
        and lead.key in ("agency", "assignment", "address")
        and clause_policy.direct(lead.key, detail)
    )
    paired = assertion_join.independent(local, refs, text)
    if explicit:
        return f, list(lead.points), True
    if paired:
        f["two_sources"] = 1.0
        return f, paired, True
    if lead and lead.key != "fragment" and lead.points and any(p["cited"] for p in lead.points):
        marks = list(lead.points)
    return f, marks, False


def evaluate(f, linear, forest):
    a = linear.get("offset", 0.0) + fsum(v * linear.get(k, 0.0) for k, v in f.items())
    leaves = []
    for root in forest:
        step = root
        while isinstance(step, (list, tuple)):
            key, cut, high, low = step
            step = high if f.get(key, 0.0) >= cut else low
        leaves.append(step)
    return a, fsum(leaves)


def combine(a, b, model):
    if model == "linear":
        return a
    if model == "trees":
        return b
    if model == "joint":
        return 0.7 * min(a, b) + 0.3 * max(a, b)
    raise ValueError("unknown local classifier")


def decision(f, score, cut):
    channel = branch(f)
    if not channel:
        return None
    # A numeric margin alone cannot trigger an escalation. It needs
    # traceable evidence for a speaker, relation or source gap.
    strong = channel == "owner" and f.get("typed_assignment") and f.get("misplaced")
    margin = score - cut[channel]
    if margin >= 0 or (strong and score >= 0.5):
        return "withhold"
    if margin >= -0.55:
        return "remind"
    return None


def review(local, refs, text, existing, *, mode, strict):
    if existing and existing[1]["route"]["action"] == "withhold":
        if strict:
            return existing
        proof = assertion_proofs.corroborate(existing, local, refs, text)
        if not proof:
            return existing
        return clause_policy.warning(
            existing[0],
            "原话可以定位到具体回答或解释。请核实省略的主语、前提和关系是否保持一致。",
            proof,
        )
    f, proof, explicit = observations(local, refs, text)
    if not proof or not any(p["cited"] for p in proof):
        return existing
    channel = "edge" if f.get("two_sources") else branch(f)
    if not channel:
        return existing
    if explicit:
        verdict = "withhold"
    elif mode == "only_proofs":
        return existing
    else:
        from meeting_agent.studio.assertion_weights import CUTS, FOREST, LINEAR, MODEL

        score = combine(*evaluate(f, LINEAR, FOREST), MODEL)
        verdict = decision(f, score, CUTS[mode])
        if not verdict or (verdict == "remind" and existing):
            return existing
    code, detail = DESCRIPTIONS[channel]
    if explicit and not f.get("two_sources"):
        key = next((k for k in ("agency", "assignment", "address") if f.get("trace_" + k)), None)
        if key:
            code, detail = clause_policy.EXPLAIN[key]
    return code, dict(
        route=dict(
            check="participant" if channel == "owner" else "joint",
            mode="strict" if strict else "auto",
            action=verdict,
            detail=detail,
        ),
        review_evidence=proof,
    )
