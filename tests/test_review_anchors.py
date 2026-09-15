"""Exact anchor contracts; these fixtures do not score semantic review quality."""

from copy import deepcopy

import pytest

from meeting_agent.review_anchors import validate_review_anchors


@pytest.fixture
def payload():
    return {
        "question": "What was the final decision, and what must Dana deliver?",
        "draft": {
            "answer": [
                {"text": "Dispatch the samples on Tuesday.", "citations": [{
                    "quote": "The style should resemble a television.",
                }]},
                {"text": "The cost is approximately twenty euros."},
            ],
            "actions": [{"title": "Prepare one inventory sheet", "owner": "Dana", "due_date": "Thursday"}],
            "uncertainties": ["Tuesday dispatch has not been approved."],
        },
        "response": {"kind": "answer"},
        "evidence": [{"text": "The style should resemble a television. Do not dispatch on Tuesday."}],
    }


def review(code="contradiction", **kwargs):
    return {"issues": [{"code": code, "detail": "Explicit fixture criticism.", **kwargs}]}


@pytest.mark.parametrize("data", [{}, {"issues": []}])
def test_no_issues_pass_without_requiring_anchor_fields(data):
    assert validate_review_anchors(data, {}) is None


@pytest.mark.parametrize("code", ["missing_required", "unresolved_reference"])
def test_question_issues_require_only_an_original_question_anchor(payload, code):
    assert validate_review_anchors(review(code, requirement_quote="final decision"), payload) is None


@pytest.mark.parametrize("code", ["missing_required", "unresolved_reference", "task_scope"])
def test_question_cannot_acquire_requirements_from_the_evidence(payload, code):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(code, requirement_quote="resemble a television",
                                       assertion_quote="Prepare one inventory sheet"), payload)


def test_task_scope_requires_both_question_and_actual_action_anchors(payload):
    issue = review("task_scope", requirement_quote="what must Dana deliver",
                   assertion_quote="one inventory sheet", action_index=0)
    assert validate_review_anchors(issue, payload) is None
    for field in ("requirement_quote", "assertion_quote"):
        incomplete = deepcopy(issue)
        incomplete["issues"][0].pop(field)
        with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
            validate_review_anchors(incomplete, payload)


@pytest.mark.parametrize("code", ["correction_not_applied", "contradiction", "unsupported_claim", "citation_support"])
def test_assertion_issues_cannot_quote_only_source_or_citations(payload, code):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(code, assertion_quote="resemble a television"), payload)


def test_assertion_cannot_quote_the_question_or_review_detail(payload):
    for text in ("what must Dana deliver", "Explicit fixture criticism."):
        with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
            validate_review_anchors(review(assertion_quote=text), payload)


def test_real_uncertainty_contradiction_is_addressable_without_claim_index(payload):
    assert validate_review_anchors(review(assertion_quote="Tuesday dispatch has not been approved."), payload) is None
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="Tuesday dispatch has not been approved.", claim_index=0), payload)


@pytest.mark.parametrize("field,value", [
    ("clarification_question", "Which sample batch do you mean?"),
    ("clarification_options", ["Initial batch", "Replacement batch"]),
    ("missing_information", ["The approved dispatch date"]),
])
def test_delivered_typed_response_text_can_anchor_assertion_issues(payload, field, value):
    payload["response"][field] = value
    text = value if isinstance(value, str) else value[0]
    assert validate_review_anchors(review(assertion_quote=text), payload) is None


def test_response_metadata_is_not_assertion_text(payload):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="answer"), payload)


@pytest.mark.parametrize("text", ["inventory sheet", "Dana", "Thursday"])
def test_action_anchor_may_locate_any_delivered_action_field(payload, text):
    assert validate_review_anchors(review(assertion_quote=text, action_index=0), payload) is None


def test_claim_anchor_must_belong_to_selected_claim(payload):
    assert validate_review_anchors(review(assertion_quote="approximately twenty", claim_index=1), payload) is None
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="approximately twenty", claim_index=0), payload)


def test_action_anchor_cannot_borrow_text_from_another_action(payload):
    payload["draft"]["actions"].append({"title": "Schedule dispatch", "owner": "Lee"})
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="Schedule dispatch", action_index=0), payload)


def test_anchor_cannot_bridge_different_output_fields(payload):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="inventory sheet Dana", action_index=0), payload)


@pytest.mark.parametrize("field", ["claim_index", "action_index"])
@pytest.mark.parametrize("index", [-1, 9, True, False, "0", 0.0, [], {}])
def test_invalid_indices_are_rejected_even_without_assertion_anchor(payload, field, index):
    with pytest.raises(ValueError, match="^REVIEW_INDEX_INVALID$"):
        validate_review_anchors(review("missing_required", requirement_quote="final decision", **{field: index}), payload)


@pytest.mark.parametrize("field", ["assertion_quote", "requirement_quote"])
@pytest.mark.parametrize("value", ["", " \t\n", 12, False, [], {}])
def test_supplied_optional_anchors_cannot_be_blank_or_wrong_type(payload, field, value):
    issue = (review("missing_required", requirement_quote="final decision", assertion_quote=value)
             if field == "assertion_quote" else
             review(assertion_quote="Dispatch the samples", requirement_quote=value))
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(issue, payload)


@pytest.mark.parametrize("code,field", [
    ("missing_required", "requirement_quote"),
    ("unresolved_reference", "requirement_quote"),
    ("contradiction", "assertion_quote"),
])
def test_missing_or_null_required_anchor_is_rejected(payload, code, field):
    for extra in ({}, {field: None}):
        with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
            validate_review_anchors(review(code, **extra), payload)


def test_optional_supplied_anchors_are_checked_against_their_own_origin(payload):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review("missing_required", requirement_quote="final decision",
                                       assertion_quote="resemble a television"), payload)
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote="Dispatch the samples",
                                       requirement_quote="approximately twenty"), payload)


@pytest.mark.parametrize("text", ["dispatch the samples", "Dispatch  the samples", "Dispatch…Tuesday"])
def test_matching_is_exact_and_contiguous_without_case_or_spacing_normalization(payload, text):
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(review(assertion_quote=text), payload)


def test_valid_anchor_does_not_claim_the_criticism_is_semantically_correct_or_mutate_input(payload):
    # A grounded quotation alone cannot tell whether there is any contradiction.
    data = review(assertion_quote="approximately twenty", claim_index=1)
    before = deepcopy((data, payload))
    assert validate_review_anchors(data, payload) is None
    assert (data, payload) == before


@pytest.mark.parametrize("data", [None, [], {"issues": None}, {"issues": {}}, {"issues": [None]},
                                  {"issues": [{"code": "unknown"}]}, {"issues": [{"code": []}]}])
def test_malformed_review_raises_only_a_fixed_safe_error(payload, data):
    with pytest.raises(ValueError, match="^REVIEW_ISSUE_INVALID$"):
        validate_review_anchors(data, payload)


def test_error_never_echoes_private_content(payload):
    private = "PRIVATE_UNPUBLISHED_MEETING_TEXT"
    with pytest.raises(ValueError) as raised:
        validate_review_anchors(review(assertion_quote=private), payload)
    assert str(raised.value) == "REVIEW_ANCHOR_INVALID"
    assert private not in str(raised.value)


@pytest.mark.parametrize("assessment,missing", [
    ("incomplete", []), ("incomplete", ["Unanchored criticism"]),
    ("complete", ["Unanchored criticism"]),
    ("insufficient", []), ("insufficient", ["Unanchored criticism"]),
])
@pytest.mark.parametrize("issue_fields", [{}, {"issues": []}])
def test_assessment_cannot_reject_output_through_legacy_coverage_fields(payload, assessment, missing, issue_fields):
    data = {"assessment": assessment, "missing_aspects": missing, **issue_fields}
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(data, payload)


@pytest.mark.parametrize("missing", [[], ["The approved dispatch date"]])
def test_insufficient_without_issues_may_confirm_an_existing_abstention(payload, missing):
    payload["draft"]["insufficient_evidence"] = True
    payload["response"] = {"kind": "abstain", "missing_information": ["The approved dispatch date"]}
    assert validate_review_anchors({"assessment": "insufficient", "missing_aspects": missing,
                                    "issues": []}, payload) is None


@pytest.mark.parametrize("response,insufficient", [
    ({"kind": "abstain"}, False), ({"kind": "abstain"}, None),
    ({"kind": "abstain"}, 1), ({"kind": "abstain"}, "true"),
    ({"kind": "answer"}, True), ({"kind": "clarify"}, True),
    ({"kind": "actions"}, True), ({}, True), (None, True),
])
def test_confirmed_abstention_requires_both_typed_response_and_strict_true_flag(payload, response, insufficient):
    payload["response"] = response
    payload["draft"]["insufficient_evidence"] = insufficient
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors({"assessment": "insufficient", "issues": []}, payload)


@pytest.mark.parametrize("assessment", ["incomplete", "insufficient", "complete"])
def test_valid_anchored_issues_allow_a_negative_assessment(payload, assessment):
    data = {"assessment": assessment, "missing_aspects": ["final decision"],
            **review("missing_required", requirement_quote="final decision")}
    assert validate_review_anchors(data, payload) is None


def test_safe_abstention_does_not_bypass_validation_of_supplied_issues(payload):
    payload["response"] = {"kind": "abstain"}
    payload["draft"]["insufficient_evidence"] = True
    data = {"assessment": "insufficient", **review("missing_required")}
    with pytest.raises(ValueError, match="^REVIEW_ANCHOR_INVALID$"):
        validate_review_anchors(data, payload)


def test_complete_without_coverage_gap_allows_no_issues(payload):
    assert validate_review_anchors({"assessment": "complete", "missing_aspects": [], "issues": []}, payload) is None


@pytest.mark.parametrize("assessment", [None, "unknown", "", 1, True, [], {}])
@pytest.mark.parametrize("has_issues", [False, True])
def test_unknown_assessment_is_rejected_even_with_a_valid_anchor(payload, assessment, has_issues):
    data = {"assessment": assessment, **(review(assertion_quote="Tuesday") if has_issues else {"issues": []})}
    with pytest.raises(ValueError, match="^REVIEW_ISSUE_INVALID$"):
        validate_review_anchors(data, payload)


def test_issues_only_call_preserves_legacy_anchor_validation_compatibility(payload):
    assert validate_review_anchors({"missing_aspects": ["No assessment was supplied"], "issues": []}, payload) is None
