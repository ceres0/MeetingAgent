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
