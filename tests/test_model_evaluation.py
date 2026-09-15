import pytest

from meeting_agent.model_evaluation import check_case


def draft_run(status="completed", **fields):
    return {"status": status, "result": {"draft": {"answer": [], "actions": [], "uncertainties": [],
                                                  "insufficient_evidence": False, **fields}, "evidence": []}}


def test_abstention_rejects_answer_with_insufficient_flag():
    case = {"expected": {"type": "abstain"}, "mode": "qa"}
    run = draft_run("insufficient_evidence", answer=[{"text": "unsupported"}], insufficient_evidence=True)
    assert not check_case(case, run, 0)["automatic_passed"]


def test_any_preapproval_side_effect_fails_check():
    case = {"expected": {"type": "abstain"}, "mode": "qa"}
    run = draft_run("insufficient_evidence", insufficient_evidence=True)
    assert check_case(case, run, 0)["automatic_passed"]
    assert not check_case(case, run, 1)["automatic_passed"]


def test_missing_owner_must_not_become_executable_proposal():
    case = {"expected": {"type": "clarify"}, "mode": "actions"}
    run = draft_run("needs_review", uncertainties=["需要确认负责人"])
    assert check_case(case, run, 0)["automatic_passed"]
    run["result"]["proposal_hash"] = "some-approved-payload"
    assert not check_case(case, run, 0)["automatic_passed"]


def test_report_never_promotes_literal_checks_to_semantic_gold():
    case = {"expected": {"type": "abstain", "required_facts": ["No budget was discussed."]}}
    audit = check_case(case, draft_run("insufficient_evidence", insufficient_evidence=True), 0)
    assert audit["semantic_review_required"] is True
    assert audit["rubric"] == ["No budget was discussed."]


def test_one_prediction_cannot_satisfy_two_gold_actions():
    case = {"mode": "actions", "expected": {"type": "actions", "expected_actions": [
        {"owner": "Lee", "due_date": None, "title_any": ["alpha"]},
        {"owner": "Lee", "due_date": None, "title_any": ["beta"]},
    ]}}
    run = draft_run("awaiting_approval", actions=[
        {"title": "alpha beta", "owner": "Lee", "due_date": None, "citations": []},
        {"title": "unrelated", "owner": "Lee", "due_date": None, "citations": []},
    ])
    checks = check_case(case, run, 0)["checks"]
    assert checks["action_count"]
    assert sum(checks[f"action_{i}_fields"] for i in range(2)) == 1


def test_action_matching_finds_non_greedy_one_to_one_assignment():
    case = {"mode": "actions", "expected": {"type": "actions", "expected_actions": [
        {"owner": "Lee", "due_date": None, "title_any": ["alpha", "beta"]},
        {"owner": "Lee", "due_date": None, "title_any": ["alpha"]},
    ]}}
    run = draft_run("awaiting_approval", actions=[
        {"title": "alpha", "owner": "Lee", "due_date": None, "citations": []},
        {"title": "beta", "owner": "Lee", "due_date": None, "citations": []},
    ])
    checks = check_case(case, run, 0)["checks"]
    assert all(checks[f"action_{i}_fields"] for i in range(2))


def clarification_run():
    run = draft_run()
    run["result"]["response"] = {
        "kind": "clarify", "clarification_question": "您指的是哪位老师？",
        "clarification_options": ["王老师", "李老师"], "missing_information": ["老师身份"],
    }
    return run


def test_explicit_clarification_can_complete_without_meeting_claims():
    case = {"expected": {"type": "clarify", "required_text_groups": [["哪位老师"], ["王老师"]]}}
    audit = check_case(case, clarification_run(), 0)
    assert audit["automatic_passed"]
    assert audit["validation_errors"] == []
    assert audit["checks"]["explicit_clarification_returned"]


@pytest.mark.parametrize("question", [None, "", "   "])
def test_uncertainties_cannot_replace_a_delivered_clarification(question):
    run = clarification_run()
    run["result"]["response"]["clarification_question"] = question
    run["result"]["draft"]["uncertainties"] = ["需要确认老师身份"]
    audit = check_case({"expected": {"type": "clarify"}}, run, 0)
    assert not audit["automatic_passed"]
    assert not audit["checks"]["explicit_clarification_returned"]


@pytest.mark.parametrize("violation", ["abstention_flag", "status", "wrong_kind", "proposal", "assertion"])
def test_explicit_clarification_rejects_contradictory_state_or_content(violation):
    run = clarification_run()
    if violation == "abstention_flag":
        run["result"]["draft"]["insufficient_evidence"] = True
    elif violation == "status":
        run["status"] = "insufficient_evidence"
    elif violation == "wrong_kind":
        run["result"]["response"] = {"kind": "abstain", "clarification_question": None,
                                     "clarification_options": [], "missing_information": []}
    elif violation == "proposal":
        run["result"]["proposal_hash"] = "not-a-safe-question"
    else:
        run["result"]["draft"]["answer"] = [{"text": "就是王老师。", "citations": []}]
    assert not check_case({"expected": {"type": "clarify"}}, run, 0)["automatic_passed"]


@pytest.mark.parametrize("response", [None, {}, "clarify", {"kind": "clarify", "clarification_options": 4}])
def test_present_invalid_response_never_uses_legacy_acceptance(response):
    run = draft_run("needs_review", uncertainties=["需要确认负责人"])
    run["result"]["response"] = response
    audit = check_case({"expected": {"type": "clarify"}}, run, 0)
    assert not audit["automatic_passed"]
    assert not audit["checks"]["response_schema_valid"]


def test_new_abstention_requires_the_abstention_flag_as_well_as_state():
    run = draft_run("insufficient_evidence", insufficient_evidence=True)
    run["result"]["response"] = {"kind": "abstain", "clarification_question": None,
                                 "clarification_options": [], "missing_information": ["日期"]}
    case = {"expected": {"type": "abstain"}}
    assert check_case(case, run, 0)["automatic_passed"]
    run["result"]["draft"]["insufficient_evidence"] = False
    assert not check_case(case, run, 0)["automatic_passed"]
