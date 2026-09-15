"""Deterministic grounding checks; these do not prove semantic entailment.

A real quote can still be attached to an unrelated assertion, or contain a negated
commitment. Human review remains mandatory before any task is created.
"""

from collections.abc import Sequence
from typing import Literal

from pydantic import ValidationError

from meeting_agent.schemas import Chunk, Draft

GROUNDING_LIMITATIONS = [
    "引用校验仅证明 quote 来自本次检索原文，不证明结论被原文语义蕴含。",
    "负责人和日期的字面匹配无法识别否定、转述或指代；创建任务前必须人工审核。",
    "检索可能遗漏上下文；无充分证据时应补充原文或问题。",
]


def validate_draft(
    draft: Draft | dict,
    evidence: Sequence[Chunk | dict],
    *,
    mode: Literal["qa", "actions"] = "qa",
    response_kind: Literal["answer", "actions", "abstain", "clarify"] | None = None,
) -> list[str]:
    """Return bounded, stable error codes without echoing untrusted model content.

    Only evidence actually delivered to the draft call is accepted. Owner/date
    matching uses each action's own valid quotes, never another action's evidence.
    """
    try:
        parsed = draft if isinstance(draft, Draft) else Draft.model_validate(draft)
    except ValidationError:
        return ["draft.invalid_schema"]
    chunks = {
        item.chunk_id: item.text
        for raw in evidence
        for item in [raw if isinstance(raw, Chunk) else Chunk.model_validate(raw)]
    }
    errors: list[str] = []
    if not chunks and not parsed.insufficient_evidence and response_kind != "clarify":
        errors.append("draft.no_evidence_requires_abstention")
    if parsed.insufficient_evidence and (parsed.answer or parsed.actions):
        errors.append("draft.abstention_must_not_assert_content")
    if not parsed.insufficient_evidence and not parsed.answer and not parsed.actions and response_kind != "clarify":
        errors.append("draft.empty_without_abstention")
    if response_kind == "clarify" and (parsed.answer or parsed.actions or parsed.insufficient_evidence):
        errors.append("draft.clarification_must_not_assert_content")
    if response_kind is not None and parsed.insufficient_evidence != (response_kind == "abstain"):
        errors.append("draft.response_kind_mismatch")
    if response_kind == "answer" and (not parsed.answer or parsed.actions):
        errors.append("draft.answer_kind_requires_answer_only")
    if response_kind == "actions" and not parsed.actions:
        errors.append("draft.actions_kind_requires_actions")
    if mode == "qa" and parsed.actions:
        errors.append("qa.actions_forbidden")

    def valid_quotes(citations, prefix: str) -> list[str]:
        accepted: list[str] = []
        for index, citation in enumerate(citations):
            key = f"{prefix}.citations[{index}]"
            if citation.chunk_id not in chunks:
                errors.append(f"{key}.chunk_not_in_context")
            elif citation.quote not in chunks[citation.chunk_id]:
                errors.append(f"{key}.quote_not_verbatim")
            else:
                accepted.append(citation.quote)
        return accepted

    for index, claim in enumerate(parsed.answer):
        valid_quotes(claim.citations, f"answer[{index}]")
    for index, action in enumerate(parsed.actions):
        prefix = f"actions[{index}]"
        quotes = valid_quotes(action.citations, prefix)
        if not action.owner:
            errors.append(f"{prefix}.owner_missing_requires_clarification")
        elif not any(action.owner in quote for quote in quotes):
            errors.append(f"{prefix}.owner_not_in_own_evidence")
        if action.due_date and not any(action.due_date in quote for quote in quotes):
            errors.append(f"{prefix}.due_date_not_in_own_evidence")
    return errors
