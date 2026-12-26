"""Offline Jev integration checks; fake decisions are never quality evidence."""

import copy
import json
from collections import Counter
from datetime import date

import pytest

from meeting_agent.config import Settings
from meeting_agent.jev_client import JevError
from meeting_agent.jev_review import JevReviewModel, review_questions
from meeting_agent.provider import MODEL_PROVIDERS, FakeModel, ModelError, make_model
from meeting_agent.schemas import ApprovalRequest, Chunk, MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

SOURCE = "行动：补充回归测试；负责人：王敏；截止：周五。"
BASE_OUTPUT = {
    "assessment": "incomplete", "missing_aspects": ["需要复核"],
    "issues": [], "rationale": "Base reviewer decision.",
}
BASE_USAGE = {
    "provider": "base-fixture", "model": "fixture-reviewer", "requests": 1,
    "input_tokens": 100, "output_tokens": 25, "latency_ms": 50,
    "cost_usd": 0.02, "cost_known": True, "unknown_usage": False,
    "schema_retries": 1, "transport_retries": 0, "truncation_retries": 0,
}
DECISION_USAGE = {
    "provider": "openrouter", "model": "typesafe/jev-1.13", "requests": 1,
    "input_tokens": 40, "output_tokens": 5, "latency_ms": 10,
    "cost_usd": 0.001, "cost_known": True, "unknown_usage": False,
}


def settings(mode="cascade", **updates):
    return Settings(_env_file=None, provider="fake", jev_mode=mode,
                    jev_api_key="jev-fixture-only", **updates)


def review_payload(mode="qa"):
    evidence = Chunk(chunk_id="chunk-1", meeting_id="meeting-1", ordinal=0,
                     text=SOURCE, line_start=1, line_end=1, char_start=0,
                     char_end=len(SOURCE)).model_dump()
    citation = {"chunk_id": "chunk-1", "quote": SOURCE}
    draft = {"answer": [], "actions": [], "uncertainties": [], "insufficient_evidence": False}
    if mode == "actions":
        draft["actions"] = [{"title": "补充回归测试", "owner": "王敏",
                             "due_date": "周五", "citations": [citation]}]
    else:
        draft["answer"] = [{"text": "王敏将在周五前补充回归测试。", "citations": [citation]}]
    return {"question": "谁负责补充回归测试，截止时间是什么？", "mode": mode,
            "draft": draft, "response": {"kind": "actions" if mode == "actions" else "answer"},
            "evidence": [evidence]}


class BaseReviewer:
    uses_evidence_units = True
    review_all_replies = True
    review_contract = "anchored-issues-v2"

    def __init__(self, error=None, usage=None):
        self.calls = []
        self.error = error
        self.usage = BASE_USAGE.copy() if usage is None else usage

    def complete(self, stage, payload):
        self.calls.append((stage, payload))
        if self.error is not None:
            raise self.error
        return copy.deepcopy(BASE_OUTPUT), self.usage.copy()


class Decisions:
    def __init__(self, probability=0.99, *, answers=None, error=None, usage=None):
        self.probability = probability
        self.answers = answers
        self.error = error
        self.usage = DECISION_USAGE.copy() if usage is None else usage
        self.calls = []

    def evaluate(self, state, questions):
        self.calls.append((state, questions))
        if self.error is not None:
            raise self.error
        answers = self.answers
        if answers is None:
            answers = {key: {"type": "noul", "noul": self.probability} for key in questions}
        return answers, self.usage.copy()


@pytest.mark.parametrize("mode,stage", [("off", "review"), ("cascade", "plan"),
                                        ("shadow", "draft")])
def test_off_and_non_review_stages_bypass_jev_without_changing_usage(mode, stage):
    base, decision = BaseReviewer(), Decisions()
    model = JevReviewModel(base, settings(mode), client=decision)
    payload = review_payload()
    output, usage = model.complete(stage, payload)
    assert output == BASE_OUTPUT and usage == BASE_USAGE
    assert base.calls == [(stage, payload)]
    assert decision.calls == []
    assert model.uses_evidence_units is True
    assert model.review_all_replies is True
    assert model.review_contract == "anchored-issues-v2"


@pytest.mark.parametrize("probability,outcome", [(0.99, "pass"), (0.7, "refer")])
def test_shadow_preserves_original_review_and_counts_both_calls(probability, outcome):
    base, decision = BaseReviewer(), Decisions(probability)
    output, usage = JevReviewModel(base, settings("shadow"), client=decision).complete("review", review_payload())
    assert output == BASE_OUTPUT
    assert len(base.calls) == len(decision.calls) == 1
    assert usage["jev_outcome"] == outcome
    assert usage["jev_fallback"] is False
    assert usage["requests"] == 2
    assert usage["input_tokens"] == 140 and usage["output_tokens"] == 30
    assert usage["cost_usd"] == pytest.approx(0.021)
    assert usage["generation_usage"] == BASE_USAGE
    assert usage["decision_usage"]["cost_usd"] == 0.001
    assert usage["unknown_usage"] is False
    assert usage["cost_known"] is True
    assert usage["latency_ms"] >= 0


@pytest.mark.parametrize("probability,expected", [(0.98, "pass"), (0.979, "refer")])
def test_cascade_only_skips_original_review_when_every_check_meets_threshold(probability, expected):
    base, decision = BaseReviewer(), Decisions(probability)
    output, usage = JevReviewModel(base, settings(), client=decision).complete("review", review_payload())
    assert usage["jev_outcome"] == expected
    assert usage["jev_fallback"] is (expected != "pass")
    assert len(base.calls) == (0 if expected == "pass" else 1)
    assert usage["requests"] == (1 if expected == "pass" else 2)
    assert usage["decision_usage"]["min_probability"] == probability
    if expected == "pass":
        assert output["assessment"] == "complete"
        assert output["issues"] == output["missing_aspects"] == []
        assert usage["generation_usage"] is None
        assert usage["input_tokens"] == 40 and usage["output_tokens"] == 5
        assert usage["cost_usd"] == 0.001
    else:
        assert output == BASE_OUTPUT


def test_one_failed_semantic_check_prevents_fast_pass():
    keys = review_questions(review_payload())[1]
    answers = {key: {"type": "noul", "noul": 1.0} for key in keys}
    answers["claim_0"]["noul"] = 0.01
    base = BaseReviewer()
    _, usage = JevReviewModel(base, settings(), client=Decisions(answers=answers)).complete("review", review_payload())
    assert len(base.calls) == 1
    assert usage["jev_outcome"] == "refer"
    assert usage["decision_usage"]["min_probability"] == 0.01


@pytest.mark.parametrize("invalid", [None, True, "0.99", -0.1, 1.1, float("nan"),
                                     float("inf"), float("-inf")])
def test_malformed_probability_falls_back_and_preserves_billable_usage(invalid):
    keys = review_questions(review_payload())[1]
    answers = {key: {"type": "noul", "noul": 1.0} for key in keys}
    answers["claim_0"]["noul"] = invalid
    base = BaseReviewer()
    output, usage = JevReviewModel(base, settings(), client=Decisions(answers=answers)).complete("review", review_payload())
    assert output == BASE_OUTPUT and len(base.calls) == 1
    assert usage["jev_outcome"] == "error" and usage["jev_fallback"] is True
    assert usage["decision_usage"]["error_code"] == "JEV_RESPONSE_INVALID"
    assert usage["input_tokens"] == 140 and usage["cost_usd"] == pytest.approx(0.021)


@pytest.mark.parametrize("answers", [{}, [], {"coverage": {"noul": 1}},
                                     {"invented_check": {"noul": 1}}])
def test_empty_missing_or_unexpected_answers_never_pass(answers):
    base = BaseReviewer()
    output, usage = JevReviewModel(base, settings(), client=Decisions(answers=answers)).complete("review", review_payload())
    assert output == BASE_OUTPUT
    assert len(base.calls) == 1
    assert usage["jev_outcome"] == "error"


@pytest.mark.parametrize("case", ["empty", "uncertain", "abstain", "clarify", "missing_information",
                                  "bad_quote", "missing_owner", "missing_response", "blank_question"])
def test_ineligible_payloads_use_original_review_without_calling_jev(case):
    payload = review_payload("actions" if case == "missing_owner" else "qa")
    if case == "empty":
        payload["draft"]["answer"] = []
    elif case == "uncertain":
        payload["draft"]["uncertainties"] = ["需要补充证据"]
    elif case in {"abstain", "clarify"}:
        payload["draft"]["answer"] = []
        payload["draft"]["insufficient_evidence"] = case == "abstain"
        payload["response"] = ({"kind": "abstain", "missing_information": ["未找到负责人"]}
                               if case == "abstain" else {"kind": "clarify", "clarification_question": "您指哪次会议的安排？"})
    elif case == "missing_information":
        payload["response"]["missing_information"] = ["尚无验收日期"]
    elif case == "bad_quote":
        payload["draft"]["answer"][0]["citations"][0]["quote"] = "这句话没有出现在原文中。"
    elif case == "missing_owner":
        payload["draft"]["actions"][0]["owner"] = None
    elif case == "missing_response":
        payload.pop("response")
    elif case == "blank_question":
        payload["question"] = " "
    base, decision = BaseReviewer(), Decisions()
    output, usage = JevReviewModel(base, settings(), client=decision).complete("review", payload)
    assert output == BASE_OUTPUT and len(base.calls) == 1
    assert decision.calls == []
    assert usage["jev_outcome"] == "skipped"
    assert usage["decision_usage"]["skip_reason"] == "ineligible"
    assert usage["requests"] == 1
    assert usage["cost_usd"] == BASE_USAGE["cost_usd"]


def test_oversized_state_uses_original_review_without_spending_on_jev():
    payload = review_payload()
    payload["evidence"][0]["text"] += "会议补充上下文。" * 300
    base, decision = BaseReviewer(), Decisions()
    _, usage = JevReviewModel(base, settings(jev_max_state_chars=1000), client=decision).complete("review", payload)
    assert len(base.calls) == 1 and decision.calls == []
    assert usage["decision_usage"]["skip_reason"] == "state_budget"


def test_prompt_uses_question_and_source_content_without_gold_or_operational_metadata():
    payload = review_payload("actions")
    payload.update(gold_label="DO_NOT_SEND_GOLD", case_id="DO_NOT_SEND_CASE_ID",
                   expected_assessment="DO_NOT_SEND_EXPECTATION", api_key="DO_NOT_SEND_SECRET",
                   aspects=["DO_NOT_SEND_PLANNER_METADATA"])
    payload["evidence"][0]["search_text"] = "DO_NOT_SEND_SEARCH_CONTEXT"
    payload["evidence"][0]["meeting_id"] = "DO_NOT_SEND_MEETING_ID"
    decision = Decisions()
    JevReviewModel(BaseReviewer(), settings(), client=decision).complete("review", payload)
    state, questions = decision.calls[0]
    serialized = json.dumps([state, questions], ensure_ascii=False)
    assert "DO_NOT_SEND" not in serialized
    assert state["question"] == payload["question"]
    assert state["evidence"] == [{"chunk_id": "chunk-1", "text": SOURCE}]
    assert {"action_0", "owner_0", "date_0", "coverage", "scope", "consistency", "references"} == set(questions)


def test_jev_failure_falls_back_and_keeps_unknown_totals_unknown():
    failed_usage = {**DECISION_USAGE, "requests": 2, "retries": 1, "input_tokens": None,
                    "output_tokens": None, "cost_usd": None, "cost_known": False,
                    "unknown_usage": True, "known_input_tokens": 40, "known_cost_usd": 0.001}
    base = BaseReviewer()
    decision = Decisions(error=JevError("JEV_TRANSPORT_ERROR", failed_usage))
    output, usage = JevReviewModel(base, settings(), client=decision).complete("review", review_payload())
    assert output == BASE_OUTPUT and len(base.calls) == 1
    assert usage["requests"] == 3
    assert usage["input_tokens"] is usage["output_tokens"] is usage["cost_usd"] is None
    assert usage["unknown_usage"] is True and usage["cost_known"] is False
    assert usage["generation_usage"]["cost_usd"] == 0.02
    assert usage["decision_usage"]["known_cost_usd"] == 0.001
    assert usage["decision_usage"]["retries"] == 1
    assert usage["transport_retries"] == 1
    assert usage["known_input_tokens"] == 140
    assert usage["known_cost_usd"] == pytest.approx(0.021)
    persisted = Workflow._safe_usage(usage)
    assert persisted["input_tokens"] is None
    assert persisted["decision_usage"]["input_tokens"] is None
    assert persisted["known_cost_usd"] == pytest.approx(0.021)


def test_fallback_reviewer_failure_preserves_both_providers_usage():
    base = BaseReviewer(error=ModelError("PROVIDER_TRANSIENT_ERROR", BASE_USAGE.copy()))
    with pytest.raises(ModelError) as raised:
        JevReviewModel(base, settings(), client=Decisions(0.1)).complete("review", review_payload())
    assert raised.value.code == "PROVIDER_TRANSIENT_ERROR"
    usage = raised.value.usage
    assert usage["requests"] == 2 and usage["input_tokens"] == 140
    assert usage["cost_usd"] == pytest.approx(0.021)
    assert usage["jev_fallback"] is True
    assert usage["decision_usage"]["outcome"] == "refer"


def test_shadow_does_not_call_jev_when_original_reviewer_fails():
    error = ModelError("PROVIDER_TRANSIENT_ERROR", BASE_USAGE.copy())
    decision = Decisions()
    with pytest.raises(ModelError) as raised:
        JevReviewModel(BaseReviewer(error=error), settings("shadow"), client=decision).complete("review", review_payload())
    assert raised.value is error
    assert raised.value.usage["requests"] == 1
    assert raised.value.usage["cost_usd"] == 0.02
    assert decision.calls == []


def test_shadow_decision_failure_keeps_original_review_and_failed_call_usage():
    base = BaseReviewer()
    decision = Decisions(error=JevError("JEV_RESPONSE_INVALID", DECISION_USAGE))
    output, usage = JevReviewModel(base, settings("shadow"), client=decision).complete("review", review_payload())
    assert output == BASE_OUTPUT
    assert len(base.calls) == len(decision.calls) == 1
    assert usage["jev_outcome"] == "error" and usage["jev_fallback"] is False
    assert usage["requests"] == 2 and usage["input_tokens"] == 140
    assert usage["cost_usd"] == pytest.approx(0.021)
    assert usage["decision_usage"]["error_code"] == "JEV_RESPONSE_INVALID"


def test_dedicated_jev_key_does_not_override_generation_credentials(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "generation-only-secret")
    monkeypatch.setenv("JEV_OPENROUTER_API_KEY", "jev-only-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "unrelated-global-secret")
    config = Settings(_env_file=None, provider="deepseek", jev_mode="cascade")
    observed = {}

    def base_factory(value):
        observed["generation_key"] = value.api_key.get_secret_value()
        return BaseReviewer()

    def decision_factory(value):
        observed["decision_key"] = value.jev_api_key.get_secret_value()
        return Decisions()

    monkeypatch.setitem(MODEL_PROVIDERS, "deepseek", base_factory)
    monkeypatch.setattr("meeting_agent.jev_review.OpenRouterJevClient", decision_factory)
    model = make_model(config)
    assert isinstance(model, JevReviewModel)
    assert observed == {"generation_key": "generation-only-secret", "decision_key": "jev-only-secret"}
    assert "jev-only-secret" not in repr(config)
    monkeypatch.delenv("JEV_OPENROUTER_API_KEY")
    assert Settings(_env_file=None).jev_api_key.get_secret_value() == ""


@pytest.mark.parametrize("mode", ["off", "shadow", "cascade"])
def test_fake_provider_factory_is_always_offline_even_with_jev_enabled(mode, monkeypatch):
    def forbidden_client(*args, **kwargs):
        pytest.fail("offline fixture must never initialize the paid Jev provider")

    monkeypatch.setattr("meeting_agent.jev_review.OpenRouterJevClient", forbidden_client)
    assert type(make_model(settings(mode))) is FakeModel


class WorkflowModel(FakeModel):
    review_all_replies = True

    def __init__(self, *, invalid_citation=False):
        self.calls = Counter()
        self.invalid_citation = invalid_citation

    def complete(self, stage, payload):
        self.calls[stage] += 1
        output, usage = super().complete(stage, payload)
        if stage == "draft":
            output["uncertainties"] = []
            output["answer"] = []
            output["response"] = {"kind": "actions"}
            if self.invalid_citation:
                output["actions"][0]["citations"][0]["chunk_id"] = "fabricated"
        return output, {**usage, "cost_usd": 0, "cost_known": True}


def workflow_fixture(tmp_path, *, invalid_citation=False, decision=None):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="交付评审", meeting_date=date(2026, 9, 10), transcript=SOURCE))
    base = WorkflowModel(invalid_citation=invalid_citation)
    decision = decision if decision is not None else Decisions()
    workflow = Workflow(store, JevReviewModel(base, settings(), client=decision), tmp_path / "checkpoints.sqlite")
    return store, meeting, base, decision, workflow


def test_jev_fast_pass_still_requires_durable_human_approval_to_create_tasks(tmp_path):
    store, meeting, base, decision, workflow = workflow_fixture(tmp_path)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", question="提取行动、负责人和截止时间"))
        assert run["status"] == "awaiting_approval"
        assert len(decision.calls) == 1 and base.calls["review"] == 0
        assert store.list_tasks("local") == []
        assert workflow.retry("local", run["run_id"])["status"] == "awaiting_approval"
        assert store.list_tasks("local") == []
        usage = run["result"]["usage"][-1]
        assert usage["jev_outcome"] == "pass"
        assert usage["decision_usage"]["checks"]["action_0"] == 0.99
        assert usage["cost_usd"] == 0.001
        done = workflow.resume("local", run["run_id"], ApprovalRequest(
            proposal_hash=run["result"]["proposal_hash"], decision="approve"))
        assert done["status"] == "completed"
        assert len(store.list_tasks("local")) == 1
    finally:
        workflow.close()


def test_jev_cannot_bypass_workflow_deterministic_citation_validation(tmp_path):
    store, meeting, base, decision, workflow = workflow_fixture(tmp_path, invalid_citation=True)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", question="提取行动、负责人和截止时间"))
        assert run["status"] == "needs_review"
        assert base.calls["draft"] == 2
        assert base.calls["review"] == 0 and decision.calls == []
        assert any("chunk_not_in_context" in error for error in run["result"]["validation_errors"])
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
    finally:
        workflow.close()


@pytest.mark.parametrize("code", ["JEV_TRANSPORT_ERROR", "JEV_AUTH_ERROR", "JEV_API_KEY_MISSING"])
def test_workflow_persists_safe_jev_failure_code_for_evaluation(tmp_path, code):
    usage = {**DECISION_USAGE, "input_tokens": None, "output_tokens": None,
             "cost_usd": None, "unknown_usage": True, "cost_known": False,
             "private_metadata": "DO_NOT_PERSIST_PROVIDER_BODY"}
    decision = Decisions(error=JevError(code, usage))
    store, meeting, base, _, workflow = workflow_fixture(tmp_path, decision=decision)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", question="提取行动、负责人和截止时间"))
        assert run["status"] == "awaiting_approval"
        assert base.calls["review"] == 1
        review_usage = run["result"]["usage"][-1]
        assert review_usage["jev_outcome"] == "error"
        assert review_usage["decision_usage"]["error_code"] == code
        assert review_usage["cost_usd"] is None and review_usage["unknown_usage"] is True
        assert "DO_NOT_PERSIST" not in json.dumps(run)
        assert "DO_NOT_PERSIST" not in json.dumps(store.list_events("local", run["run_id"]))
    finally:
        workflow.close()
