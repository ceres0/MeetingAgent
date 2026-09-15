"""Bind local human source-review attestations to the evaluated content.

This verifies artifact consistency, not reviewer identity or a cryptographic
signature. A local file's declaration must never be described as authentication.
"""

import hashlib
import json
from datetime import datetime

_TOP_REVIEW_FIELDS = frozenset({
    "human_verified", "annotation_status", "human_review_metadata", "validation",
})
_CASE_REVIEW_FIELDS = frozenset({"human_verified", "annotation_status", "source_review"})


def _sha256(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def review_content_sha256(dataset: dict) -> str:
    """Hash the same content before/after review, excluding only added audit fields.

    Sources, full transcripts, questions, expected facts/evidence/actions, modes,
    splits, original authorship and independence declarations remain bound. Call
    this on the raw complete dataset, before filtering cases or normalizing it.
    """
    content = {key: value for key, value in dataset.items() if key not in _TOP_REVIEW_FIELDS}
    content["cases"] = [
        {key: value for key, value in case.items() if key not in _CASE_REVIEW_FIELDS}
        for case in dataset.get("cases", [])]
    return _sha256(content)


def source_review_records_sha256(dataset: dict) -> str:
    """Bind the retained per-case review records as well as their subject matter."""
    return _sha256([{"case_id": case.get("case_id"), "source_review": case.get("source_review")}
                    for case in dataset.get("cases", [])])


def validate_review_binding(dataset: dict) -> None:
    """Raise ValueError on stale, incomplete, inconsistent or mixed review claims.

    Unreviewed datasets without human claims remain supported. Partial approvals
    require the same full-content binding as an entirely approved dataset.
    """
    if not isinstance(dataset, dict):
        raise ValueError("Evaluation dataset must be a JSON object")
    cases = dataset.get("cases", [])
    if not isinstance(cases, list) or any(not isinstance(case, dict) for case in cases):
        raise ValueError("Evaluation dataset cases must be JSON objects")
    if any("human_verified" in item and type(item["human_verified"]) is not bool
           for item in [dataset, *cases]):
        raise ValueError("Human verification flags must be explicit booleans")
    metadata = dataset.get("human_review_metadata")
    claims_review = (dataset.get("human_verified") is True or metadata is not None
                     or any(c.get("human_verified") is True or "source_review" in c for c in cases))
    if not claims_review:
        return
    if not isinstance(metadata, dict) or metadata.get("reviewer_type") != "human":
        raise ValueError("Human source review requires bound human reviewer metadata")
    if metadata.get("identity_assurance") != "reviewer_attestation_not_authentication":
        raise ValueError("Human source review must retain the attestation identity boundary")
    if metadata.get("approved_content_sha256") != review_content_sha256(dataset):
        raise ValueError("Reviewed dataset content changed after source approval")
    if metadata.get("approved_reviews_sha256") != source_review_records_sha256(dataset):
        raise ValueError("Source review records changed after import")
    if not cases or len({c.get("case_id") for c in cases}) != len(cases):
        raise ValueError("Reviewed dataset needs unique cases with complete review records")
    approved = 0
    for case in cases:
        review = case.get("source_review")
        if not isinstance(review, dict) or review.get("decision") not in {
            "approved", "changes_requested",
        }:
            raise ValueError("Every reviewed case requires an explicit source review decision")
        for key in ("reviewer", "reviewed_at", "notes"):
            if not isinstance(review.get(key), str) or not review[key].strip():
                raise ValueError(f"Source review requires a nonempty {key}")
        try:
            when = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Source review timestamp must be ISO 8601") from exc
        if when.tzinfo is None:
            raise ValueError("Source review timestamp requires a timezone")
        accepted = review["decision"] == "approved"
        if case.get("human_verified") is not accepted:
            raise ValueError("Case human verification disagrees with its source review decision")
        status = "human_source_review_approved" if accepted else "changes_requested"
        if case.get("annotation_status") != status:
            raise ValueError("Case annotation status disagrees with source review decision")
        if accepted:
            checks = ["question_is_unambiguous_or_intentionally_clarify",
                      "required_facts_supported", "quotes_sufficient_in_context"]
            if case.get("expected", {}).get("type") == "abstain":
                checks.append("negative_claim_checked_against_full_transcript")
            if case.get("mode") == "actions":
                checks.append("action_owner_and_deadline_supported")
            if any(review.get(check) is not True for check in checks):
                raise ValueError("Approved source annotations require all applicable checks")
            approved += 1
    all_approved = approved == len(cases)
    if dataset.get("human_verified") is not all_approved:
        raise ValueError("Dataset human verification requires all cases to be approved")
    status = "human_source_review_approved" if all_approved else "changes_requested"
    if dataset.get("annotation_status") != status:
        raise ValueError("Dataset annotation status disagrees with source review decisions")
    if (type(metadata.get("approved_cases")) is not int or type(metadata.get("total_cases")) is not int
            or metadata["approved_cases"] != approved or metadata["total_cases"] != len(cases)):
        raise ValueError("Source review totals disagree with per-case decisions")
