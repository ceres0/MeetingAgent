"""Bind the selected generation behavior to both preview and server job."""

from pydantic import StrictBool

from meeting_agent.studio import evidence_generation as evidence
from meeting_agent.studio import intelligence as base
from meeting_agent.studio.gateway import AgentError

DEFAULT_EXTRACT = True


class ToolRequest(base.ToolRequest):
    source_sentences: StrictBool | None = None


class ApprovedTool(base.ApprovedTool):
    source_sentences: StrictBool | None = None


def prepare(doc, payload, gateway, workspace, verifier=None):
    choice = getattr(payload, "source_sentences", None)
    use_extract = DEFAULT_EXTRACT if choice is None else choice
    engine = evidence if use_extract else base
    plan = engine.prepare(doc, payload, gateway, workspace, verifier)
    if not evidence.eligible(payload, plan):
        if choice is True:
            raise AgentError("invalid_tool_input")
        return plan
    plan.preview["source_sentences"] = use_extract
    return plan


def generate(gateway, doc, payload, plan, progress, verifier=None):
    engine = evidence if plan.preview.get("generation") == evidence.PROFILE else base
    return engine.generate(gateway, doc, payload, plan, progress, verifier)
