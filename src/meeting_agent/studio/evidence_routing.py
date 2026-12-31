"""Choose the source selection route before consent. Never retry through a different route."""

from meeting_agent.storage import _hash
from meeting_agent.studio import evidence_index as ix
from meeting_agent.studio import evidence_windows as windows
from meeting_agent.studio import intelligence as base
from meeting_agent.studio.gateway import AgentError

MARGIN = 0.30


def use_local(turns, question):
    index, _ = ix.build(turns)
    ranked = windows.rank(index, list(index), question, "fixed")
    # If all eligible speakers fit, or the last slot has a distinct winner,
    # asking a model to rerank is unlikely to change the set of cited turns.
    return len(ranked) <= 3 or ranked[2].score - ranked[3].score >= MARGIN


def prepare(doc, payload, gateway, workspace, verifier=None, *, policy):
    plan = windows.prepare(doc, payload, gateway, workspace, verifier)
    if plan.preview.get("generation") != ix.PROFILE:
        raise AgentError("invalid_tool_input")
    local = policy == "fixed" or (
        policy == "auto" and use_local(plan.windows[0], plan.wire_question)
    )
    view = plan.preview
    if local:
        view["max_requests"] = 0
        view["disclosure"]["turns"] = [list(t) for t in plan.windows[0]]
        view["characters"] = sum(len(t[2]) for t in plan.windows[0])
    view["preview_hash"] = _hash([view["preview_hash"], policy, local, MARGIN])
    return plan


class _LocalSelection:
    """Run the normal value, masking and evidence guards with no transport."""

    provider = "local-index"

    def complete(self, _model, _system, data, _limit):
        return windows.select({}, data["turns"], data["question"], method="fixed"), 0


def generate(gateway, doc, payload, plan, progress, verifier=None):
    if plan.preview.get("max_requests") != 0:
        return windows.generate(gateway, doc, payload, plan, progress, verifier)
    if plan.preview.get("generation") != ix.PROFILE:
        raise AgentError("invalid_tool_input")
    progress(0)
    reply = base.generate(_LocalSelection(), doc, payload, plan, lambda _: None, verifier)
    return dict(reply, generation=ix.PROFILE, requests=0, model="本机选句")
