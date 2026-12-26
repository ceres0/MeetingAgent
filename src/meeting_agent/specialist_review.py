"""Bounded, source-first specialist review through the workflow's model port.

These reports contain observable source claims and short explanations, never
private reasoning. Review is advisory: callers must retain their source, field,
coverage, approval and execution checks. No provider or task store is called here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from copy import deepcopy
from typing import Literal

from pydantic import Field

from meeting_agent.review_anchors import validate_action_review
from meeting_agent.schemas import (
    ActionReviewIssue,
    ModelActionCoverageReview,
    StrictModel,
)

SPECIALIST_REVIEW_VERSION = "specialist-source-first-v1"
SPECIALIST_ROLES = ("action_boundary", "temporal_condition")
SPECIALIST_STAGES = frozenset({
    "specialist_evidence", "specialist_compare", "specialist_adjudicate",
})
SPECIALIST_ERROR_CODES = frozenset({
    "SPECIALIST_EVIDENCE_OUTSIDE_SCOPE", "SPECIALIST_SOURCE_REQUIRED",
    "SPECIALIST_INDEPENDENCE_VIOLATION", "SPECIALIST_ROLE_MISMATCH",
    "SPECIALIST_QUOTE_OUTSIDE_SOURCE", "SPECIALIST_REJECTION_UNANCHORED",
    "SPECIALIST_ISSUE_EVIDENCE_MISSING", "SPECIALIST_ASSERTION_UNANCHORED",
    "SPECIALIST_DECISION_COVERAGE", "SPECIALIST_TOO_MANY_ISSUES",
})


class SourceObservation(StrictModel):
    statement: str = Field(min_length=1, max_length=320)
    quote: str = Field(min_length=1, max_length=400)
    evidence_ids: list[str] = Field(min_length=1, max_length=12)


class SourceUnknown(StrictModel):
    statement: str = Field(min_length=1, max_length=320)
    evidence_ids: list[str] = Field(default_factory=list, max_length=12)


class SpecialistEvidence(StrictModel):
    role: Literal["action_boundary", "temporal_condition"]
    facts: list[SourceObservation] = Field(default_factory=list, max_length=16)
    counterexamples: list[SourceObservation] = Field(default_factory=list, max_length=12)
    unknowns: list[SourceUnknown] = Field(default_factory=list, max_length=12)
    summary: str = Field(min_length=1, max_length=400)


class SpecialistIssue(ActionReviewIssue):
    assertion_quote: str | None = Field(default=None, min_length=1, max_length=320)


class SpecialistComparison(ModelActionCoverageReview):
    role: Literal["action_boundary", "temporal_condition"]
    issues: list[SpecialistIssue] = Field(default_factory=list, max_length=8)


class SpecialistDecision(StrictModel):
    issue_id: str = Field(min_length=1, max_length=32)
    verdict: Literal["retain", "dismiss", "unknown"]
    evidence_ids: list[str] = Field(min_length=1, max_length=12)
    reason: str = Field(min_length=1, max_length=320)


class SpecialistAdjudication(StrictModel):
    decisions: list[SpecialistDecision] = Field(min_length=1, max_length=16)
    rationale: str = Field(min_length=1, max_length=600)


SPECIALIST_SCHEMAS = {
    "specialist_evidence": SpecialistEvidence,
    "specialist_compare": SpecialistComparison,
    "specialist_adjudicate": SpecialistAdjudication,
}


def risk_reasons(payload: dict) -> list[str]:
    """Observable routing hints, not a claim that other cases are semantically safe."""
    if payload.get("mode") != "actions":
        return []
    actions = payload.get("draft", {}).get("actions", [])
    candidates = payload.get("reconciliation_candidates", [])
    reasons = []
    if len(actions) > 1 or len(candidates) > 1:
        reasons.append("multiple_action_boundaries")
    if payload.get("coverage_window"):
        reasons.append("empty_window_coverage")
    if any(item.get("disposition") != "retained" for item in payload.get("dispositions", [])):
        reasons.append("candidate_disposition")
    if any(item.get("condition") or item.get("semantic_status") in {
        "conditional", "cancelled", "superseded", "conflicted",
    } or item.get("related_item_ids") or item.get("supersedes_item_ids") for item in actions):
        reasons.append("revision_or_condition")
    if any(value.get("support") in {"ambiguous", "contradicted", "insufficient"}
           and item.get(field) is not None
           for item in actions for field, value in item.get("field_support", {}).items()):
        reasons.append("contested_concrete_field")
    text = "\n".join(unit.get("quote", "") for unit in payload.get("evidence_units", []))
    if re.search(r"改为|改到|改期|取消|作废|更正|前提|只有|如果|等待|审批|预算|下周|本周|明天|后天", text):
        reasons.append("temporal_or_conditional_source")
    return reasons


def _registry(payload: dict) -> set[str]:
    return {unit["unit_id"] for unit in payload.get("evidence_units", [])}


def _check_ids(identifiers: list[str], allowed: set[str]) -> None:
    if len(set(identifiers)) != len(identifiers) or any(item not in allowed for item in identifiers):
        raise ValueError("SPECIALIST_EVIDENCE_OUTSIDE_SCOPE")


def _compatible(comparison: dict) -> dict:
    return {key: value for key, value in comparison.items() if key in ModelActionCoverageReview.model_fields} | {
        "issues": [{key: value for key, value in issue.items() if key != "assertion_quote"}
                   for issue in comparison.get("issues", [])],
    }


def _assertion_text(issue: dict, payload: dict) -> str:
    actions = payload.get("draft", {}).get("actions", [])
    action = next((item for item in actions if item.get("item_id") == issue.get("item_id")), {})
    value = action
    for key in issue["field_path"].split("."):
        value = value.get(key) if isinstance(value, dict) else None
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def validate_specialist_request(stage: str, payload: dict) -> None:
    if not payload.get("evidence_units"):
        raise ValueError("SPECIALIST_SOURCE_REQUIRED")
    if stage == "specialist_evidence" and set(payload) - {
        "question", "mode", "meeting_date", "meeting_timezone", "evidence_units", "coverage_window",
        "role", "specialist_contract",
    }:
        raise ValueError("SPECIALIST_INDEPENDENCE_VIOLATION")


def validate_specialist_output(stage: str, output: dict, payload: dict) -> None:
    """Bind all observations, criticisms and adjudication to the supplied scope."""
    validate_specialist_request(stage, payload)
    parsed = SPECIALIST_SCHEMAS[stage].model_validate(output).model_dump(mode="json")
    allowed = _registry(payload)
    if stage in {"specialist_evidence", "specialist_compare"} and parsed["role"] != payload.get("role"):
        raise ValueError("SPECIALIST_ROLE_MISMATCH")
    if stage == "specialist_evidence":
        units = {unit["unit_id"]: unit["quote"] for unit in payload["evidence_units"]}
        for group in ("facts", "counterexamples", "unknowns"):
            for item in parsed[group]:
                _check_ids(item["evidence_ids"], allowed)
                if group != "unknowns" and not any(item["quote"] in units[key] for key in item["evidence_ids"]):
                    raise ValueError("SPECIALIST_QUOTE_OUTSIDE_SOURCE")
    elif stage == "specialist_compare":
        validate_action_review(_compatible(parsed), payload)
        if parsed["assessment"] != "complete" and not parsed["issues"]:
            raise ValueError("SPECIALIST_REJECTION_UNANCHORED")
        for issue in parsed["issues"]:
            if not issue.get("evidence_ids"):
                raise ValueError("SPECIALIST_ISSUE_EVIDENCE_MISSING")
            _check_ids(issue["evidence_ids"], allowed)
            quote = issue.get("assertion_quote")
            if issue["field_path"] == "actions":
                if quote is not None:
                    raise ValueError("SPECIALIST_ASSERTION_UNANCHORED")
            elif not quote or quote not in _assertion_text(issue, payload):
                raise ValueError("SPECIALIST_ASSERTION_UNANCHORED")
    else:
        expected = {item["issue_id"] for item in payload.get("disputed_issues", [])}
        actual = [item["issue_id"] for item in parsed["decisions"]]
        if len(set(actual)) != len(actual) or set(actual) != expected:
            raise ValueError("SPECIALIST_DECISION_COVERAGE")
        for decision in parsed["decisions"]:
            _check_ids(decision["evidence_ids"], allowed)


def _source_payload(payload: dict, role: str) -> dict:
    # A strict allowlist prevents future draft/candidate fields leaking into the
    # independent stage. Each expert sees exactly the same original evidence.
    result = {key: deepcopy(payload[key]) for key in (
        "question", "mode", "meeting_date", "meeting_timezone", "evidence_units", "coverage_window",
    ) if key in payload}
    result.update(role=role, specialist_contract=SPECIALIST_REVIEW_VERSION)
    return result


def _issue_key(issue: dict) -> str:
    # Only identical, grounded concerns count as consensus. Similar field names
    # can hide opposing semantic judgments and must still be adjudicated.
    return json.dumps(issue, ensure_ascii=False, sort_keys=True)


def _usage_record(stage: str, usage: dict | list) -> dict:
    # Workflow._complete returns cumulative usage. Keep only this invocation's
    # last record; cached usage describes its original call, not new billing.
    if isinstance(usage, list):
        usage = next((item for item in reversed(usage) if item.get("stage") == stage), {})
    return {key: usage.get(key) for key in (
        "stage", "provider", "model", "requests", "input_tokens", "output_tokens", "latency_ms", "unknown_usage", "cache_reused",
    ) if key in usage} | {"stage": stage}


def run_specialist_review(
    payload: dict,
    call: Callable[[str, dict], tuple[dict, dict | list]],
    *,
    enabled: bool = True,
) -> tuple[dict | None, dict]:
    """Return a normal action review plus bounded audit, or None for legacy review.

    All four/five logical stages pass through ``call``; its durable budget and
    cache are authoritative. Exceptions propagate so an incomplete specialist
    run cannot silently become a successful ordinary review.
    """
    reasons = risk_reasons(payload) if enabled else []
    audit = {"contract": SPECIALIST_REVIEW_VERSION, "triggered": bool(reasons),
             "risk_reasons": reasons, "evidence_reports": [], "comparisons": [],
             "adjudication": None, "usage": [], "logical_calls": 0,
             "usage_scope": "Recorded stage usage; cache reuse is not new billed consumption."}
    if not reasons:
        return None, audit

    def invoke(stage, request):
        validate_specialist_request(stage, request)
        output, usage = call(stage, request)
        validate_specialist_output(stage, output, request)
        audit["logical_calls"] += 1
        audit["usage"].append(_usage_record(stage, usage))
        return SPECIALIST_SCHEMAS[stage].model_validate(output).model_dump(mode="json")

    # Complete both independent source reads before exposing any generated draft.
    for role in SPECIALIST_ROLES:
        audit["evidence_reports"].append(invoke("specialist_evidence", _source_payload(payload, role)))
    for report in audit["evidence_reports"]:
        request = deepcopy(payload)
        request.update(role=report["role"], source_report=report, specialist_contract=SPECIALIST_REVIEW_VERSION)
        audit["comparisons"].append(invoke("specialist_compare", request))

    comparisons = audit["comparisons"]
    keys = [{_issue_key(issue) for issue in comparison["issues"]} for comparison in comparisons]
    all_issues = {}
    for comparison in comparisons:
        for issue in comparison["issues"]:
            all_issues.setdefault(_issue_key(issue), issue)
    common = keys[0] & keys[1]
    final_issues = [issue for key, issue in all_issues.items() if key in common]
    if keys[0] != keys[1]:
        disputed = [{"issue_id": f"issue_{index + 1}", "issue": issue}
                    for index, issue in enumerate(issue for key, issue in all_issues.items() if key not in common)]
        adjudication_payload = deepcopy(payload)
        adjudication_payload.update(
            specialist_contract=SPECIALIST_REVIEW_VERSION, evidence_reports=audit["evidence_reports"],
            comparisons=comparisons, disputed_issues=disputed,
            authority="Advisory semantic review only; never overrides hard validation or approval.",
        )
        audit["adjudication"] = invoke("specialist_adjudicate", adjudication_payload)
        decisions = {item["issue_id"]: item for item in audit["adjudication"]["decisions"]}
        final_issues.extend(item["issue"] for item in disputed if decisions[item["issue_id"]]["verdict"] != "dismiss")
    review = {"assessment": "incomplete" if final_issues else "complete", "missing_aspects": [],
              "rationale": "专业复核已完成；存在待处理的证据争议。" if final_issues else "专业复核未发现有证据锚点的待处理问题。",
              "issues": [{key: value for key, value in issue.items() if key != "assertion_quote"}
                         for issue in final_issues]}
    # Preserve every issue rather than silently dropping concerns at the schema
    # limit. The caller must stop/review an overlarge result.
    if len(final_issues) > 8:
        raise ValueError("SPECIALIST_TOO_MANY_ISSUES")
    validate_action_review(review, payload)
    audit["recorded_requests"] = sum(item.get("requests") or 0 for item in audit["usage"])
    return review, audit
