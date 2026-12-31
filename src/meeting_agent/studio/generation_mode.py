"""Bind authorization, the preview and cost to the same server-selected route."""

from pydantic import StrictBool, field_validator, model_validator

from meeting_agent.studio import evidence_generation as evidence
from meeting_agent.studio import evidence_index, evidence_routing, evidence_windows
from meeting_agent.studio import intelligence as base
from meeting_agent.studio.gateway import AgentError

DEFAULT_EXTRACT = True
# The published comparison checks this value. No client can set the policy.
SELECTION = "fixed"


class ToolRequest(base.ToolRequest):
    source_sentences: StrictBool | None = None
    indexed_evidence: StrictBool | None = None


class ApprovedTool(base.ApprovedTool):
    source_sentences: StrictBool | None = None
    indexed_evidence: StrictBool | None = None
    allow_cloud: StrictBool

    @field_validator("allow_cloud", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if type(value) is not bool:
            raise ValueError("explicit consent required")
        return value

    @model_validator(mode="after")
    def local_request(self):
        if not self.allow_cloud and (
            self.tool != "ask"
            or self.condense
            or self.strict_evidence
            or self.balanced_evidence
            or self.source_sentences is False
            or self.indexed_evidence is False
            or not evidence.applies(self.question, 4)
        ):
            raise ValueError("local selection only")
        return self


def prepare(doc, payload, gateway, workspace, verifier=None):
    choice = getattr(payload, "source_sentences", None)
    use_extract = DEFAULT_EXTRACT if choice is None else choice
    engine = evidence if use_extract else base
    plan = engine.prepare(doc, payload, gateway, workspace, verifier)
    requested = getattr(payload, "indexed_evidence", None)
    eligible = evidence.eligible(payload, plan)
    offered = evidence_windows.eligible(payload, plan)
    if (not eligible and choice is True) or (requested and not (use_extract and offered)):
        raise AgentError("invalid_tool_input")
    if eligible:
        active = (
            use_extract
            and offered
            and (requested if requested is not None else SELECTION != "legacy")
        )
        if active:
            plan = evidence_routing.prepare(
                doc,
                payload,
                gateway,
                workspace,
                verifier,
                policy="fixed" if SELECTION == "fixed" else "auto",
            )
        plan.preview["source_sentences"] = use_extract
        if offered:
            plan.preview.update(indexed_available=True, indexed_evidence=active)
    if getattr(payload, "allow_cloud", None) is False and plan.preview["max_requests"]:
        raise AgentError("invalid_tool_input")
    return plan


def generate(gateway, doc, payload, plan, progress, verifier=None):
    mode = plan.preview.get("generation")
    if getattr(payload, "allow_cloud", None) is False and (
        mode != evidence_index.PROFILE or plan.preview["max_requests"] != 0
    ):
        raise AgentError("invalid_tool_input")
    if mode == evidence_index.PROFILE:
        return evidence_routing.generate(gateway, doc, payload, plan, progress, verifier)
    engine = evidence if mode == evidence.PROFILE else base
    return engine.generate(gateway, doc, payload, plan, progress, verifier)


class _OnDevice:
    # An isolated selector. It has no network transport, even with gateway credentials.
    available = True
    models = ["local-index"]
    provider = "local-index"
    endpoint = "local"


def local_excerpts(doc, question, workspace, verifier=None):
    req = ToolRequest(
        source_revision=doc["source_revision"],
        base_revision=doc["revision"],
        tool="ask",
        question=question,
        model="local-index",
        source_sentences=True,
        indexed_evidence=True,
    )
    gate = _OnDevice()
    plan = base.prepare(doc, req, gate, workspace, verifier)
    if not evidence_windows.eligible(req, plan):
        raise AgentError("excerpt_scope")
    plan = evidence_routing.prepare(doc, req, gate, workspace, verifier, policy="fixed")
    if plan.preview["max_requests"] != 0:
        raise AgentError("invalid_tool_input")
    return evidence_routing.generate(gate, doc, req, plan, lambda _: None, verifier)
