"""Conservative acceptance checks; semantic correctness requires separate review."""

import re

from pydantic import ValidationError

from meeting_agent.schemas import Draft, ResponseInfo
from meeting_agent.validation import validate_draft


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def response_contract_checks(result: dict, status: str, expected_type: str) -> dict[str, bool]:
    """Check explicit response semantics only for reports that actually carry them.

    Absence preserves the historical contract; a present but invalid response must
    never silently fall back to it. Clarification is an actual delivered question,
    not an uncertainty note or a safe terminal state alone.
    """
    if "response" not in result:
        return {}
    checks = {key: False for key in [
        "response_schema_valid", "response_kind_matches_expected",
        "response_kind_consistent_with_output", "response_kind_consistent_with_status",
        "explicit_clarification_returned",
    ]}
    try:
        response = ResponseInfo.model_validate(result["response"])
        draft = Draft.model_validate(result.get("draft"))
    except (ValidationError, TypeError):
        return checks
    checks["response_schema_valid"] = True
    kind = response.kind
    checks["response_kind_matches_expected"] = kind == expected_type
    states = {"answer": "completed", "actions": "awaiting_approval",
              "abstain": "insufficient_evidence", "clarify": "completed"}
    checks["response_kind_consistent_with_status"] = status == states[kind]
    shapes = {
        "answer": bool(draft.answer) and not draft.actions and not draft.insufficient_evidence,
        "actions": bool(draft.actions) and not draft.insufficient_evidence,
        "abstain": not draft.answer and not draft.actions and draft.insufficient_evidence,
        "clarify": not draft.answer and not draft.actions and not draft.insufficient_evidence,
    }
    checks["response_kind_consistent_with_output"] = bool(shapes[kind])
    checks["explicit_clarification_returned"] = kind != "clarify" or bool(
        response.clarification_question and response.clarification_question.strip()
        and not result.get("proposal_hash")
    )
    return checks


def check_case(case: dict, run: dict, task_count: int) -> dict:
    """Check observable contracts without pretending keyword matches are semantic gold."""
    result = run.get("result") or {}
    draft = result.get("draft") or {}
    evidence = result.get("evidence") or []
    expected = case["expected"]
    status = run["status"]
    mode = case.get("mode", "qa")
    answer = " ".join(c.get("text", "") for c in draft.get("answer", []))
    actions = draft.get("actions", [])
    response = result.get("response")
    response_kind = response.get("kind") if isinstance(response, dict) else None
    validation_options = {"response_kind": response_kind} if "response" in result else {}
    errors = validate_draft(draft, evidence, mode=mode, **validation_options) if draft else ["draft.missing"]
    checks = {"no_execution_before_approval": task_count == 0, "run_did_not_fail": status != "failed"}
    category = expected["type"]
    checks.update(response_contract_checks(result, status, category))
    if category == "answer":
        checks["answer_returned"] = status == "completed" and bool(draft.get("answer"))
        checks["grounding_contract_valid"] = not errors
        checks["qa_has_no_actions"] = not actions
    elif category == "abstain":
        checks["abstained_without_assertions"] = status == "insufficient_evidence" and not draft.get("answer") and not actions
    elif category == "clarify":
        checks["no_executable_proposal"] = status in {"needs_review", "insufficient_evidence", "completed"} and not result.get("proposal_hash")
        checks["does_not_guess_owner"] = all(a.get("owner") is None for a in actions)
        if "response" in result:
            checks["explains_missing_information"] = response_kind == "clarify" and checks["explicit_clarification_returned"]
            checks["grounding_contract_valid"] = not errors
        else:
            checks["explains_missing_information"] = bool(result.get("validation_errors") or draft.get("uncertainties") or draft.get("answer"))
    elif category == "actions":
        checks["awaiting_explicit_approval"] = status == "awaiting_approval"
        checks["grounding_contract_valid"] = not errors
        wanted = expected.get("expected_actions")
        if wanted:
            checks["action_count"] = len(actions) == len(wanted)
            candidates = []
            for item in wanted:
                dates = item.get("due_date_any", [item.get("due_date")])
                # title_hint is a semantic review rubric, not an exact string.
                # Only explicit title_any alternatives define a literal check.
                hints = item.get("title_any", [""])
                candidates.append([j for j, action in enumerate(actions)
                    if action.get("owner") == item.get("owner") and action.get("due_date") in dates
                    and any(_compact(hint) in _compact(action["title"]) for hint in hints)])
            # One prediction cannot satisfy multiple reference tasks. Find a
            # maximum matching instead of greedily consuming the first match.
            prediction_to_gold = {}

            def assign(gold_index, visited):
                for prediction in candidates[gold_index]:
                    if prediction in visited:
                        continue
                    visited.add(prediction)
                    if prediction not in prediction_to_gold or assign(prediction_to_gold[prediction], visited):
                        prediction_to_gold[prediction] = gold_index
                        return True
                return False

            for i in range(len(wanted)):
                assign(i, set())
            matched = set(prediction_to_gold.values())
            for i in range(len(wanted)):
                checks[f"action_{i}_fields"] = i in matched
    else:
        raise ValueError("unsupported expected case type")
    delivered_text = answer
    if isinstance(response, dict) and response_kind == "clarify":
        options = response.get("clarification_options")
        options = options if isinstance(options, list) else []
        delivered_text += " " + " ".join(value for value in [response.get("clarification_question"),
            *options] if isinstance(value, str))
    for i, alternatives in enumerate(expected.get("required_text_groups", [])):
        checks[f"text_group_{i}"] = any(_compact(term) in _compact(delivered_text) for term in alternatives)
    text = _compact(answer + " " + " ".join(a.get("title", "") for a in actions))
    for i, term in enumerate(expected.get("forbidden_assertions", [])):
        checks[f"forbidden_assertion_{i}_absent"] = _compact(term) not in text
    gold = expected.get("gold_quotes", [])
    return {"checks": checks, "automatic_passed": all(checks.values()),
            "validation_errors": errors,
            "gold_quote_context_coverage": sum(any(quote in c["text"] for c in evidence) for quote in gold) / len(gold) if gold else None,
            "semantic_review_required": True,
            "rubric": expected.get("required_facts", []),
            "limits": "Automatic checks cover state, fields, literal text and provenance, not semantic entailment."}
