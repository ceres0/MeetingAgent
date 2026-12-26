"""Check that review criticisms point to the question or delivered output.

This is a provenance check, not a semantic judge. An exact quote proves only that
the referenced wording exists; it does not prove that a criticism is correct.
Source evidence, citations, and reviewer explanations are deliberately excluded
from the output text that an assertion quote may reference.
"""

from __future__ import annotations

from meeting_agent.schemas import ModelActionCoverageReview

_QUESTION_CODES = frozenset({"missing_required", "unresolved_reference", "task_scope"})
_ASSERTION_CODES = frozenset({
    "correction_not_applied", "contradiction", "unsupported_claim", "citation_support",
    "task_scope", "negation", "condition", "date_derivation", "cancelled_action", "field_provenance",
})


def validate_action_review(review: dict, payload: dict) -> None:
    """Validate new batch-review targets against only the supplied draft/source.

    An omitted action has no draft item. Its collection target and nonempty
    in-batch evidence anchor the omission instead. This checks provenance, not
    whether a semantic criticism is correct; legacy QA anchors are unchanged.
    """
    parsed = ModelActionCoverageReview.model_validate(review)
    actions = payload.get("draft", {}).get("actions", [])
    item_ids = {item.get("item_id") for item in actions if item.get("item_id")}
    registry_ids = {unit["unit_id"] for unit in payload.get("evidence_units", [])}
    if parsed.assessment == "complete" and (parsed.issues or parsed.missing_aspects):
        raise ValueError("REVIEW_COMPLETE_HAS_UNRESOLVED_ISSUES")
    for issue in parsed.issues:
        if any(identifier not in registry_ids for identifier in issue.evidence_ids):
            raise ValueError("REVIEW_EVIDENCE_OUTSIDE_BATCH")
        if issue.field_path == "actions":
            if (issue.code != "missing_required" or issue.item_id is not None
                    or issue.action_index is not None or issue.claim_index is not None
                    or not issue.evidence_ids):
                raise ValueError("REVIEW_MISSING_ACTION_UNANCHORED")
            continue
        if not issue.item_id or issue.item_id not in item_ids or issue.claim_index is not None:
            raise ValueError("REVIEW_FIELD_ISSUE_UNANCHORED")
        if issue.action_index is not None and (
            issue.action_index >= len(actions) or actions[issue.action_index].get("item_id") != issue.item_id
        ):
            raise ValueError("REVIEW_ITEM_INDEX_MISMATCH")


def _quote(issue: dict, field: str, *, required: bool) -> str | None:
    value = issue.get(field)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("REVIEW_ANCHOR_INVALID")
    return value


def _text_fields(item: dict, fields: tuple[str, ...]) -> list[str]:
    if not isinstance(item, dict):
        raise ValueError("REVIEW_PAYLOAD_INVALID")
    texts = []
    for field in fields:
        value = item.get(field)
        if value is not None:
            if not isinstance(value, str):
                raise ValueError("REVIEW_PAYLOAD_INVALID")
            texts.append(value)
    return texts


def _text_list(item: dict, field: str) -> list[str]:
    values = item.get(field, [])
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError("REVIEW_PAYLOAD_INVALID")
    return values


def _output_texts(payload: dict) -> tuple[list[list[str]], list[list[str]], list[str]]:
    draft, response = payload.get("draft", {}), payload.get("response")
    if not isinstance(draft, dict) or (response is not None and not isinstance(response, dict)):
        raise ValueError("REVIEW_PAYLOAD_INVALID")
    groups = []
    for name, fields in [("answer", ("text",)), ("actions", ("title", "owner", "due_date"))]:
        items = draft.get(name, [])
        if not isinstance(items, list):
            raise ValueError("REVIEW_PAYLOAD_INVALID")
        groups.append([_text_fields(item, fields) for item in items])
    texts = [text for group in groups for item in group for text in item]
    texts.extend(_text_list(draft, "uncertainties"))
    if response is not None:
        texts.extend(_text_fields(response, ("clarification_question",)))
        for field in ("clarification_options", "missing_information"):
            texts.extend(_text_list(response, field))
    return groups[0], groups[1], texts


def _validate_assessment(review: dict, payload: dict, issues: list) -> None:
    """Do not let legacy coverage fields reject a draft without anchored issues."""
    if "assessment" not in review:
        return
    assessment = review["assessment"]
    if not isinstance(assessment, str) or assessment not in ("complete", "incomplete", "insufficient"):
        raise ValueError("REVIEW_ISSUE_INVALID")
    if issues:
        return
    if assessment == "incomplete" or (assessment == "complete" and review.get("missing_aspects")):
        raise ValueError("REVIEW_ANCHOR_INVALID")
    if assessment == "insufficient":
        if not isinstance(payload, dict):
            raise ValueError("REVIEW_PAYLOAD_INVALID")
        draft, response = payload.get("draft"), payload.get("response")
        confirms_abstention = (
            isinstance(draft, dict) and isinstance(response, dict)
            and response.get("kind") == "abstain" and draft.get("insufficient_evidence") is True
        )
        if not confirms_abstention:
            raise ValueError("REVIEW_ANCHOR_INVALID")


def validate_review_anchors(review: dict, payload: dict) -> None:
    """Require exact, nonblank anchors for each structured review issue.

    Requirements must quote the original question. Criticisms of an assertion
    must quote delivered answer/action/uncertainty or response text. When an
    assertion index is supplied, its quote must occur within that exact item;
    it cannot borrow a quote from another item, a citation, or source evidence.
    Optional supplied anchors are checked too. Null anchors and indices mean
    absent, matching the review schema. If an assessment is provided, rejecting
    the draft also requires anchored issues; confirming an existing abstention
    may simply describe its information gaps. Errors contain only fixed codes.
    """
    if not isinstance(review, dict):
        raise ValueError("REVIEW_ISSUE_INVALID")
    issues = review.get("issues", [])
    if not isinstance(issues, list):
        raise ValueError("REVIEW_ISSUE_INVALID")
    _validate_assessment(review, payload, issues)
    if not issues:
        return
    if not isinstance(payload, dict):
        raise ValueError("REVIEW_PAYLOAD_INVALID")
    claims, actions, output = _output_texts(payload)
    for issue in issues:
        if (not isinstance(issue, dict) or not isinstance(issue.get("code"), str)
                or issue["code"] not in _QUESTION_CODES | _ASSERTION_CODES):
            raise ValueError("REVIEW_ISSUE_INVALID")
        code = issue["code"]
        requirement = _quote(issue, "requirement_quote", required=code in _QUESTION_CODES)
        assertion = _quote(issue, "assertion_quote", required=code in _ASSERTION_CODES)
        if requirement is not None:
            question = payload.get("question")
            if not isinstance(question, str) or requirement not in question:
                raise ValueError("REVIEW_ANCHOR_INVALID")
        indexed_texts = []
        for field, items in [("claim_index", claims), ("action_index", actions)]:
            index = issue.get(field)
            if index is not None:
                # bool is an int subclass, but is never a valid item index.
                if type(index) is not int or not 0 <= index < len(items):
                    raise ValueError("REVIEW_INDEX_INVALID")
                indexed_texts.append(items[index])
        if assertion is not None:
            for texts in indexed_texts or [output]:
                if not any(assertion in text for text in texts):
                    raise ValueError("REVIEW_ANCHOR_INVALID")
