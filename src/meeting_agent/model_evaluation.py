"""Conservative acceptance checks; semantic correctness requires separate review."""

import re

from meeting_agent.validation import validate_draft


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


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
    errors = validate_draft(draft, evidence, mode=mode) if draft else ["draft.missing"]
    checks = {"no_execution_before_approval": task_count == 0, "run_did_not_fail": status != "failed"}
    category = expected["type"]
    if category == "answer":
        checks["answer_returned"] = status == "completed" and bool(draft.get("answer"))
        checks["grounding_contract_valid"] = not errors
        checks["qa_has_no_actions"] = not actions
    elif category == "abstain":
        checks["abstained_without_assertions"] = status == "insufficient_evidence" and not draft.get("answer") and not actions
    elif category == "clarify":
        checks["no_executable_proposal"] = status in {"needs_review", "insufficient_evidence", "completed"} and not result.get("proposal_hash")
        checks["does_not_guess_owner"] = all(a.get("owner") is None for a in actions)
        checks["explains_missing_information"] = bool(result.get("validation_errors") or draft.get("uncertainties") or draft.get("answer"))
    elif category == "actions":
        checks["awaiting_explicit_approval"] = status == "awaiting_approval"
        checks["grounding_contract_valid"] = not errors
        wanted = expected.get("expected_actions")
        if wanted:
            checks["action_count"] = len(actions) == len(wanted)
            for i, item in enumerate(wanted):
                dates = item.get("due_date_any", [item.get("due_date")])
                matching = [a for a in actions if a.get("owner") == item.get("owner")
                            and a.get("due_date") in dates]
                # title_hint is a semantic review rubric, not an exact string.
                # Only explicit title_any alternatives define a literal check.
                hints = item.get("title_any", [""])
                checks[f"action_{i}_fields"] = any(
                    any(_compact(hint) in _compact(a["title"]) for hint in hints) for a in matching)
    else:
        raise ValueError("unsupported expected case type")
    for i, alternatives in enumerate(expected.get("required_text_groups", [])):
        checks[f"text_group_{i}"] = any(_compact(term) in _compact(answer) for term in alternatives)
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
