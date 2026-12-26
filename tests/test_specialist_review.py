"""Source-first routing and scripted review calibration; no live quality claims."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.provider import DeepSeekModel, FakeModel, model_attempt_hook
from meeting_agent.schemas import ModelActionCoverageReview
from meeting_agent.specialist_review import (
    SPECIALIST_REVIEW_VERSION,
    SPECIALIST_ROLES,
    run_specialist_review,
    validate_specialist_output,
)
from meeting_agent.validation import validate_draft


def payload():
    texts = ["小陈负责发送指南，改到10月14日，审批通过后执行。", "小王不负责发送指南；原定的搬运任务已经取消。"]
    units = build_evidence_units([
        {"meeting_id": "meeting", "chunk_id": f"chunk-{index}", "text": text,
         "char_start": index * 100, "char_end": index * 100 + len(text),
         "line_start": index + 1, "line_end": index + 1}
        for index, text in enumerate(texts)
    ])
    return {"question": "整理全部已确认或有条件的行动项", "mode": "actions",
            "meeting_date": "2026-10-10", "meeting_timezone": "Asia/Shanghai",
            "evidence_units": units,
            "draft": {"answer": [], "actions": [{"item_id": "send", "title": "发送指南",
                "owner": "小陈", "due_date": "2026-10-14", "condition": "审批通过",
                "semantic_status": "conditional"}], "uncertainties": [], "insufficient_evidence": False},
            "reconciliation_candidates": [{"item_id": "historical", "title": "原定发送指南"}],
            "dispositions": [{"candidate_id": "historical", "disposition": "superseded"}]}


def source_report(role, request):
    unit = request["evidence_units"][0]
    return {"role": role, "facts": [{"statement": "发送指南是有条件的承诺。", "quote": "审批通过后执行",
             "evidence_ids": [unit["unit_id"]]}], "counterexamples": [],
            "unknowns": [{"statement": "审批是否通过尚未明确。", "evidence_ids": [unit["unit_id"]]}],
            "summary": "只根据直接原文记录事实和未知。"}


def issue(request, *, detail="当前负责人错误，应为小陈。", field="owner", quote="小陈"):
    return {"code": "unsupported_claim", "detail": detail, "item_id": "send", "field_path": field,
            "action_index": 0, "claim_index": None, "error_type": "content_error",
            "evidence_ids": [request["evidence_units"][0]["unit_id"]],
            "suggested_action": "repair", "assertion_quote": quote}


def comparison(role, *issues):
    return {"role": role, "assessment": "incomplete" if issues else "complete", "missing_aspects": [],
            "rationale": "脚本控制：按预先冻结的意见返回。", "issues": list(issues)}


class ScriptedSpecialists:
    def __init__(self, reviews=None, verdict="dismiss"):
        self.calls = []
        self.reviews = reviews or {}
        self.verdict = verdict

    def __call__(self, stage, request):
        self.calls.append((stage, deepcopy(request)))
        if stage == "specialist_evidence":
            result = source_report(request["role"], request)
        elif stage == "specialist_compare":
            result = self.reviews.get(request["role"], comparison(request["role"]))
        else:
            result = {"decisions": [{"issue_id": item["issue_id"], "verdict": self.verdict,
                      "evidence_ids": [request["evidence_units"][0]["unit_id"]],
                      "reason": "控制试次的原文裁决。"} for item in request["disputed_issues"]],
                      "rationale": "主持仅处理已列争议。"}
        # Mirrors _complete's public return contract, including older records.
        return deepcopy(result), [{"stage": "earlier", "requests": 99},
                                  {"stage": stage, "requests": 1, "input_tokens": 10, "output_tokens": 5}]


@pytest.mark.parametrize("enabled", [False, True])
def test_no_extra_calls_when_disabled_or_low_risk(enabled):
    request = payload()
    if enabled:
        request["evidence_units"][0]["quote"] = "小陈负责发送指南。"
        request["evidence_units"][1]["quote"] = "今天讨论材料。"
        request["draft"]["actions"][0].update(condition=None, semantic_status="confirmed")
        request["dispositions"] = []
    call = ScriptedSpecialists()
    output, audit = run_specialist_review(request, call, enabled=enabled)
    assert output is None and audit["triggered"] is False and call.calls == []


def test_both_source_reads_are_independent_and_complete_before_draft_is_seen():
    request = payload()
    request["covered_actions"] = request["draft"]["actions"]
    original = deepcopy(request)
    call = ScriptedSpecialists()
    review, audit = run_specialist_review(request, call)
    assert [stage for stage, _ in call.calls] == ["specialist_evidence"] * 2 + ["specialist_compare"] * 2
    for index, (_, independent) in enumerate(call.calls[:2]):
        assert independent["role"] == SPECIALIST_ROLES[index]
        assert independent["evidence_units"] == request["evidence_units"]
        assert not set(independent) & {"draft", "reconciliation_candidates", "dispositions", "covered_actions", "source_report"}
    assert "comparisons" not in call.calls[2][1]
    assert call.calls[2][1]["source_report"]["role"] == "action_boundary"
    assert review["assessment"] == "complete" and audit["logical_calls"] == audit["recorded_requests"] == 4
    assert request == original
    ModelActionCoverageReview.model_validate(review)


def test_honest_unknown_owner_does_not_force_a_semantic_rejection():
    request = payload()
    request["draft"]["actions"][0]["owner"] = None
    review, audit = run_specialist_review(request, ScriptedSpecialists())
    assert review["assessment"] == "complete" and audit["adjudication"] is None


def test_scripted_negative_exposes_missed_error_and_consensus_is_not_dismissed():
    request = payload()
    request["draft"]["actions"][0]["owner"] = "小王"
    finding = issue(request, quote="小王")
    # The ordinary control misses the wrong owner; both specialist controls flag it.
    ordinary_control = {"assessment": "complete", "missing_aspects": [], "rationale": "漏判控制"}
    reviews = {role: comparison(role, finding) for role in SPECIALIST_ROLES}
    review, audit = run_specialist_review(request, ScriptedSpecialists(reviews))
    assert ordinary_control["assessment"] == "complete" and review["assessment"] == "incomplete"
    assert review["issues"][0]["item_id"] == "send" and "assertion_quote" not in review["issues"][0]
    assert audit["logical_calls"] == 4 and audit["adjudication"] is None


@pytest.mark.parametrize("verdict,expected", [("dismiss", "complete"), ("retain", "incomplete"), ("unknown", "incomplete")])
def test_scripted_false_rejection_is_adjudicated_and_unknown_stays_blocking(verdict, expected):
    request = payload()
    finding = issue(request)
    reviews = {"action_boundary": comparison("action_boundary", finding)}
    call = ScriptedSpecialists(reviews, verdict=verdict)
    review, audit = run_specialist_review(request, call)
    assert review["assessment"] == expected
    assert audit["logical_calls"] == audit["recorded_requests"] == 5
    assert call.calls[-1][0] == "specialist_adjudicate"
    assert len(audit["evidence_reports"]) == 2 and audit["adjudication"]["decisions"][0]["verdict"] == verdict


@pytest.mark.parametrize("change,code", [
    (lambda report: report["facts"][0].update(evidence_ids=["foreign"]), "SPECIALIST_EVIDENCE_OUTSIDE_SCOPE"),
    (lambda report: report["facts"][0].update(quote="小王不负责"), "SPECIALIST_QUOTE_OUTSIDE_SOURCE"),
    (lambda report: report.update(role="temporal_condition"), "SPECIALIST_ROLE_MISMATCH"),
])
def test_source_observations_are_bound_to_their_own_units(change, code):
    request = {key: value for key, value in payload().items() if key in {"question", "mode", "evidence_units"}}
    request["role"] = "action_boundary"
    report = source_report(request["role"], request)
    change(report)
    with pytest.raises(ValueError, match=code):
        validate_specialist_output("specialist_evidence", report, request)


@pytest.mark.parametrize("mutation", [
    {"assertion_quote": "审批通过"}, {"item_id": "historical"}, {"evidence_ids": []},
    {"evidence_ids": ["foreign"]}, {"assertion_quote": None},
])
def test_field_criticism_cannot_borrow_history_other_fields_or_missing_evidence(mutation):
    request = payload() | {"role": "action_boundary"}
    finding = issue(request) | mutation
    with pytest.raises(ValueError):
        validate_specialist_output("specialist_compare", comparison("action_boundary", finding), request)


def test_unexplained_rejection_is_not_a_successful_comparison():
    request = payload() | {"role": "action_boundary"}
    result = comparison("action_boundary") | {"assessment": "incomplete"}
    with pytest.raises(ValueError, match="SPECIALIST_REJECTION_UNANCHORED"):
        validate_specialist_output("specialist_compare", result, request)


def test_omitted_action_has_a_collection_anchor_instead_of_a_fabricated_item():
    request = payload() | {"role": "action_boundary"}
    request["draft"]["actions"] = []
    finding = {"code": "missing_required", "detail": "遗漏有条件的发送指南承诺。", "item_id": None,
               "field_path": "actions", "action_index": None, "claim_index": None,
               "error_type": "content_error", "evidence_ids": [request["evidence_units"][0]["unit_id"]],
               "suggested_action": "repair", "assertion_quote": None}
    validate_specialist_output("specialist_compare", comparison("action_boundary", finding), request)


def test_overlarge_issue_union_stops_instead_of_silently_dropping_findings():
    request = payload()
    first = [issue(request, detail=f"边界问题{index}") for index in range(5)]
    second = [issue(request, detail=f"时序问题{index}") for index in range(5)]
    call = ScriptedSpecialists({"action_boundary": comparison("action_boundary", *first),
                               "temporal_condition": comparison("temporal_condition", *second)}, verdict="retain")
    with pytest.raises(ValueError, match="SPECIALIST_TOO_MANY_ISSUES"):
        run_specialist_review(request, call)
    assert len(call.calls[-1][1]["disputed_issues"]) == 10


@pytest.mark.parametrize("ids", [["invented"], ["issue_1", "issue_1"], []])
def test_adjudicator_cannot_invent_repeat_or_omit_issue_ids(ids):
    request = payload() | {"disputed_issues": [{"issue_id": "issue_1", "issue": issue(payload())}]}
    result = {"rationale": "非法裁决控制。", "decisions": [
        {"issue_id": identifier, "verdict": "dismiss", "evidence_ids": [request["evidence_units"][0]["unit_id"]],
         "reason": "尝试消除争议。"} for identifier in ids]}
    with pytest.raises(ValueError):
        validate_specialist_output("specialist_adjudicate", result, request)


def test_callback_budget_exhaustion_propagates_without_fallback():
    calls = []

    def exhausted(stage, request):
        calls.append(stage)
        raise RuntimeError("PERSISTED_BUDGET_EXHAUSTED")

    with pytest.raises(RuntimeError, match="PERSISTED_BUDGET_EXHAUSTED"):
        run_specialist_review(payload(), exhausted)
    assert calls == ["specialist_evidence"]


def test_complete_specialist_opinion_cannot_make_unsupported_owner_pass_hard_checks():
    request = payload()
    action = request["draft"]["actions"][0]
    action.update(owner="小赵", citations=[{"chunk_id": "chunk-0", "quote": request["evidence_units"][0]["quote"]}])
    review, _ = run_specialist_review(request, ScriptedSpecialists())
    assert review["assessment"] == "complete"
    unit = request["evidence_units"][0]
    chunk = {key: unit[key] for key in ("chunk_id", "meeting_id", "char_start", "char_end", "line_start", "line_end")}
    chunk.update(ordinal=0, text=unit["quote"])
    assert "actions[0].owner_not_in_own_evidence" in validate_draft(
        request["draft"], [chunk], mode="actions")


class Responses:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.messages = []

    def invoke(self, messages):
        self.messages.append([item.content for item in messages])
        return SimpleNamespace(content=json.dumps(next(self.responses), ensure_ascii=False),
            usage_metadata={"input_tokens": 10, "output_tokens": 5}, response_metadata={"finish_reason": "stop"})


def test_structured_provider_handles_all_specialist_contracts_with_attempt_budget_hooks():
    request = payload()
    scripted = ScriptedSpecialists({"action_boundary": comparison("action_boundary", issue(request))})
    # Generate frozen controlled responses, then replay via the actual adapter.
    expected, _ = run_specialist_review(request, scripted)
    responses = [scripted(stage, data)[0] for stage, data in list(scripted.calls)]
    client = Responses(*responses)
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    attempts = []
    with model_attempt_hook(attempts.append):
        output, audit = run_specialist_review(request, model.complete)
    assert output == expected and len(client.messages) == len(attempts) == 5
    assert audit["recorded_requests"] == 5
    assert "SpecialistEvidence" in client.messages[0][0]
    assert "SpecialistComparison" in client.messages[2][0]
    assert "SpecialistAdjudication" in client.messages[4][0]
    assert "draft" not in json.loads(client.messages[0][1])


def test_structured_provider_rejects_leaked_independent_input_before_transport():
    client = Responses()
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    with pytest.raises(ValueError, match="SPECIALIST_INDEPENDENCE_VIOLATION"):
        model.complete("specialist_evidence", payload() | {"role": "action_boundary"})
    assert client.messages == []


def test_specialist_protocol_error_uses_existing_single_schema_repair_and_fixed_code():
    request = payload() | {"role": "action_boundary"}
    bad = comparison("action_boundary", issue(request, quote="非草稿内容"))
    good = comparison("action_boundary")
    client = Responses(bad, good)
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    output, usage = model.complete("specialist_compare", request)
    assert output["assessment"] == "complete" and usage["schema_retries"] == 1 and usage["requests"] == 2
    assert usage["schema_diagnostics"][0]["validation_code"] == "SPECIALIST_ASSERTION_UNANCHORED"
    assert "非草稿内容" not in client.messages[1][-1]


def test_fake_model_supports_independent_and_compare_stages_without_network():
    attempts = []
    with model_attempt_hook(attempts.append):
        review, audit = run_specialist_review(payload(), FakeModel().complete)
    assert review["assessment"] == "complete" and audit["logical_calls"] == len(attempts) == 4
    assert audit["recorded_requests"] == 0
    assert audit["contract"] == SPECIALIST_REVIEW_VERSION


def test_specialist_setting_can_be_disabled_and_is_in_shared_workflow_options():
    assert Settings(_env_file=None).workflow_options["specialist_review_enabled"] is True
    assert Settings(_env_file=None, AGENT_SPECIALIST_REVIEW_ENABLED=False).workflow_options["specialist_review_enabled"] is False
