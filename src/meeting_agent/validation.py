"""Deterministic grounding checks; these do not prove semantic entailment.

A real quote can still be attached to an unrelated assertion, or contain a negated
commitment. Human review remains mandatory before any task is created.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from datetime import date
from typing import Literal

from pydantic import ValidationError

from meeting_agent.evidence_units import _LINE_BREAK, _unit_registry
from meeting_agent.schemas import Chunk, Draft
from meeting_agent.semantic_dates import derive_due_date

GROUNDING_LIMITATIONS = [
    "引用校验仅证明 quote 来自本次检索原文，不证明结论被原文语义蕴含。",
    "负责人和日期的字面匹配无法识别否定、转述或指代；创建任务前必须人工审核。",
    "检索可能遗漏上下文；无充分证据时应补充原文或问题。",
]


def is_human_completable_error(error: str) -> bool:
    """Only an honestly unknown owner may enter a reviewable proposal.

    Source, semantic and provenance failures remain blocking. An unsupported
    asserted owner cannot be laundered into a human completion by this filter.
    """
    return re.fullmatch(r"actions\[\d+\]\.owner_missing_requires_clarification", error) is not None


def validate_draft(
    draft: Draft | dict,
    evidence: Sequence[Chunk | dict],
    *,
    mode: Literal["qa", "actions"] = "qa",
    response_kind: Literal["answer", "actions", "abstain", "clarify"] | None = None,
    evidence_units: list[dict] | None = None,
    workspace_id: str | None = None,
    meeting_id: str | None = None,
    source_revision: str | None = None,
    transcript: str | None = None,
    authorized_human_event_ids: frozenset[str] | set[str] = frozenset(),
    authorized_human_changes: dict | None = None,
    strict_semantics: bool = False,
    meeting_date: date | str | None = None,
    meeting_timezone: str | None = None,
) -> list[str]:
    """Return bounded, stable error codes without echoing untrusted model content.

    Only evidence actually delivered to the draft call is accepted. Owner/date
    matching uses each action's own valid quotes, never another action's evidence.
    """
    try:
        parsed = draft if isinstance(draft, Draft) else Draft.model_validate(draft)
    except ValidationError:
        return ["draft.invalid_schema"]
    try:
        source_chunks = [raw if isinstance(raw, Chunk) else Chunk.model_validate(raw) for raw in evidence]
        registry = _unit_registry(evidence_units) if evidence_units is not None else {}
    except (ValueError, TypeError):
        return ["evidence.source_or_scope_error"]
    chunks = {item.chunk_id: item.text for item in source_chunks}
    errors: list[str] = []
    enforce_source_identity = strict_semantics or any(value is not None for value in (
        transcript, workspace_id, meeting_id, source_revision, evidence_units,
    ))
    source_line_ends = [match.end() for match in _LINE_BREAK.finditer(transcript)] if transcript is not None else []

    def source_coordinates_match(text, char_start, char_end, line_start, line_end):
        if char_start < 0 or char_end != char_start + len(text):
            return False
        if transcript is None:
            return True
        return (char_end <= len(transcript) and transcript[char_start:char_end] == text
                and line_start == bisect_right(source_line_ends, char_start) + 1
                and line_end == bisect_left(source_line_ends, char_end) + 1)

    for item in source_chunks:
        for key, expected in (("workspace_id", workspace_id), ("meeting_id", meeting_id), ("source_revision", source_revision)):
            if expected is not None and getattr(item, key) != expected:
                errors.append(f"evidence.{key}_mismatch")
        if enforce_source_identity and not source_coordinates_match(item.text, item.char_start, item.char_end, item.line_start, item.line_end):
            errors.append("evidence.source_coordinates_mismatch")
    for unit in registry.values():
        for key, expected in (("workspace_id", workspace_id), ("meeting_id", meeting_id), ("source_revision", source_revision)):
            if expected is not None and unit.get(key) != expected:
                errors.append(f"evidence.{key}_mismatch")
        if not source_coordinates_match(unit["quote"], unit["char_start"], unit["char_end"], unit["line_start"], unit["line_end"]):
            errors.append("evidence.source_coordinates_mismatch")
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
                valid = True
                if citation.evidence_id is not None:
                    unit = registry.get(citation.evidence_id)
                    if unit is None:
                        errors.append(f"{key}.evidence_id_not_in_context")
                        valid = False
                    elif any(getattr(citation, field) != unit.get(field) for field in (
                        "chunk_id", "quote", "meeting_id", "workspace_id", "source_revision", "char_start", "char_end", "line_start", "line_end")):
                        errors.append(f"{key}.source_coordinates_mismatch")
                        valid = False
                elif strict_semantics and source_revision is not None:
                    errors.append(f"{key}.source_identity_missing")
                    valid = False
                if valid:
                    accepted.append(citation.quote)
        return accepted

    for index, claim in enumerate(parsed.answer):
        valid_quotes(claim.citations, f"answer[{index}]")
        support = claim.field_support.get("text")
        if strict_semantics and support is None:
            errors.append(f"answer[{index}].field_support.text.missing")
        if support is not None:
            prefix = f"answer[{index}].field_support.text"
            own_ids = {citation.evidence_id for citation in claim.citations if citation.evidence_id}
            if support.origin.startswith("human_") or support.human_change_event_id:
                errors.append(f"{prefix}.human_origin_not_authorized")
            if not support.supporting_evidence_ids and support.support == "supported":
                errors.append(f"{prefix}.supporting_evidence_missing")
            if any(identifier not in registry or identifier not in own_ids for identifier in (
                support.supporting_evidence_ids + support.contradicting_evidence_ids
            )):
                errors.append(f"{prefix}.evidence_id_not_in_context")
            if support.origin == "meeting_inferred" and not support.derivation:
                errors.append(f"{prefix}.derivation_missing")
            if support.support != "supported":
                errors.append(f"{prefix}.{support.support}")
    for index, action in enumerate(parsed.actions):
        prefix = f"actions[{index}]"
        quotes = valid_quotes(action.citations, prefix)
        human_fields: set[str] = set()
        own_ids = {citation.evidence_id for citation in action.citations if citation.evidence_id}
        if action.source_action_quote and not any(action.source_action_quote in quote for quote in quotes):
            errors.append(f"{prefix}.source_action_quote_not_in_own_evidence")
        for field, support in action.field_support.items():
            key = f"{prefix}.field_support.{field}"
            value = getattr(action, field)
            # Unknown completion state never grants execution authority, even
            # when the underlying prerequisite is real and source-supported.
            # Missing optional values likewise assert no inferred meeting fact.
            nonasserting_default = (
                field == "duplicate_resolution" and value == "unresolved"
                or field == "condition_status" and value == "unknown" and (
                    action.condition is None or support.support in {"insufficient", "ambiguous"}
                )
            )
            nonasserting_value = value is None or nonasserting_default
            field_ids = support.supporting_evidence_ids + support.contradicting_evidence_ids
            if any(identifier not in registry or identifier not in own_ids for identifier in field_ids):
                errors.append(f"{key}.evidence_id_not_in_context")
            if support.origin.startswith("human_"):
                event = support.human_change_event_id
                if not event or event not in authorized_human_event_ids:
                    errors.append(f"{key}.human_event_not_authorized")
                elif authorized_human_changes is not None and authorized_human_changes.get(event) != {
                    "item_id": action.item_id, "field": field, "value": getattr(action, field),
                }:
                    errors.append(f"{key}.human_event_binding_mismatch")
                else:
                    human_fields.add(field)
                if support.supporting_evidence_ids:
                    errors.append(f"{key}.human_override_cannot_claim_meeting_support")
            else:
                if support.human_change_event_id:
                    errors.append(f"{key}.meeting_origin_has_human_event")
                if support.support == "supported" and not support.supporting_evidence_ids:
                    errors.append(f"{key}.supporting_evidence_missing")
                if (support.origin == "meeting_inferred" and not support.derivation
                        and not (nonasserting_value and support.support in {"insufficient", "ambiguous"})):
                    errors.append(f"{key}.derivation_missing")
            # These defaults do not assert a meeting fact or grant authority.
            # Keep their provenance checks above, but do not require evidence
            # proving an unknown condition or an unresolved duplicate decision.
            if support.support != "supported" and value is not None and not nonasserting_default:
                errors.append(f"{key}.{support.support}")
        if action.duplicate_resolution == "confirmed_distinct" and (
            "duplicate_resolution" not in human_fields or authorized_human_changes is None
        ):
            errors.append(f"{prefix}.duplicate_confirmation_not_authorized")
        def field_quotes(field: str, action=action, quotes=quotes, own_ids=own_ids) -> list[str]:
            support = action.field_support.get(field)
            if support is None:
                return quotes
            return [registry[identifier]["quote"] for identifier in support.supporting_evidence_ids
                    if identifier in own_ids and identifier in registry]

        owner_quotes = field_quotes("owner")
        date_quotes = field_quotes("due_date")
        condition_support = action.field_support.get("condition")
        if (action.condition and condition_support and condition_support.raw_value is not None
                and not any(condition_support.raw_value in quote for quote in field_quotes("condition"))):
            errors.append(f"{prefix}.condition_source_quote_not_in_own_evidence")
        if not action.owner:
            errors.append(f"{prefix}.owner_missing_requires_clarification")
        elif "owner" not in human_fields and not any(action.owner in quote for quote in owner_quotes):
            # Resolve first person only from a unique, explicit source annotation.
            owner_support = action.field_support.get("owner")
            owner_ids = set(owner_support.supporting_evidence_ids) if owner_support else own_ids
            speakers = {metadata["speaker"] for identifier in owner_ids if identifier in registry
                        for metadata in registry[identifier].get("source_metadata", []) if metadata.get("speaker")}
            if not (action.owner_raw == "我" and owner_support and owner_support.origin == "meeting_inferred"
                    and owner_support.derivation and speakers == {action.owner}
                    and any("我" in quote for quote in owner_quotes)):
                errors.append(f"{prefix}.owner_not_in_own_evidence")
        date_supported = action.due_date is None or any(action.due_date in quote for quote in date_quotes)
        if action.due_raw and "due_date" not in human_fields and not any(action.due_raw in quote for quote in date_quotes):
            errors.append(f"{prefix}.due_raw_not_in_own_evidence")
        if action.due_raw and action.due_date and action.due_raw != action.due_date and "due_date" not in human_fields:
            derived = derive_due_date(action.due_raw, meeting_date, meeting_timezone)
            date_supported = (derived["due_date"] == action.due_date and not derived["due_date_ambiguous"]
                              and action.due_date_derivation == derived["due_date_derivation"]
                              and any(action.due_raw in quote for quote in date_quotes))
        if not date_supported and "due_date" not in human_fields:
            errors.append(f"{prefix}.due_date_not_in_own_evidence")
        if strict_semantics:
            for field in ("title", "owner", "due_date", "condition"):
                has_value = getattr(action, field) is not None or (field == "due_date" and action.due_raw is not None)
                if has_value and field not in action.field_support:
                    errors.append(f"{prefix}.field_support.{field}.missing")
            if action.semantic_status in {"proposed", "superseded", "cancelled", "conflicted"}:
                errors.append(f"{prefix}.semantic_status_not_executable")
            if action.semantic_status == "conditional" and not action.condition:
                errors.append(f"{prefix}.condition_missing")
            if action.condition and action.semantic_status != "conditional":
                errors.append(f"{prefix}.condition_requires_conditional_status")
            if action.condition_status == "waived_by_human" and "condition_status" not in human_fields:
                errors.append(f"{prefix}.condition_waiver_not_authorized")
            if action.condition and action.condition_status == "fulfilled" and "condition_status" not in action.field_support:
                errors.append(f"{prefix}.condition_fulfillment_source_missing")
    return errors
