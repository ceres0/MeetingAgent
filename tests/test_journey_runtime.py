"""Physical-budget enforcement with real adapter retries and local transports."""

import json
import signal
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from meeting_agent.config import Settings
from meeting_agent.journey_runtime import EvaluationBudget, JourneyTrace, _deadline
from meeting_agent.model_transport import TransportError
from meeting_agent.provider import DeepSeekModel, FakeModel, ModelError


class LocalClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        result = next(self.responses)
        if isinstance(result, BaseException):
            raise result
        return result


def response(content=None, usage=None):
    return SimpleNamespace(content=content or json.dumps({"queries": ["计划"], "rationale": "本地协议测试"}),
                           usage_metadata=usage if usage is not None else {"input_tokens": 12, "output_tokens": 8},
                           response_metadata={"finish_reason": "stop"})


def traced(tmp_path, *responses, cap=5, secrets=()):
    client = LocalClient(*responses)
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    budget = EvaluationBudget(tmp_path / "budget.sqlite", max_requests=cap)
    trace = JourneyTrace(model, tmp_path / "trace", budget, secrets)
    trace.trial_id = "offline-trial"
    return model, client, budget, trace


def test_exact_sixty_default_cap_and_twenty_minute_ceiling(tmp_path):
    budget = EvaluationBudget(tmp_path / "budget.sqlite")
    before = budget.snapshot()
    assert before["limits"]["max_requests"] == 60
    assert before["limits"]["max_seconds"] == 1200
    assert before["limits"]["deadline"] - before["limits"]["started"] == pytest.approx(1200, abs=.01)
    for index in range(60):
        budget.reserve(f"trial-{index}", "plan", 1)
    with pytest.raises(TransportError, match="EVALUATION_BUDGET_EXHAUSTED"):
        budget.reserve("sixty-first", "plan", 1)
    assert budget.snapshot()["used_requests"] == 60
    with pytest.raises(ValueError):
        EvaluationBudget(tmp_path / "too-many.sqlite", max_requests=61)
    with pytest.raises(ValueError):
        EvaluationBudget(tmp_path / "too-long.sqlite", max_seconds=1201)


@pytest.mark.parametrize("options", [{"max_requests": True}, {"max_requests": 1.5},
                                     {"max_seconds": True}, {"max_input_chars": float("nan")},
                                     {"max_input_chars": 1.5}])
def test_invalid_limits_cannot_create_fractional_or_unbounded_budget(tmp_path, options):
    with pytest.raises(ValueError):
        EvaluationBudget(tmp_path / "budget.sqlite", **options)


def test_concurrent_reservations_share_one_atomic_cap(tmp_path):
    budget = EvaluationBudget(tmp_path / "budget.sqlite", max_requests=7, max_input_chars=70)

    def attempt(number):
        try:
            return budget.reserve(f"trial-{number}", "draft", 10)[0]
        except TransportError as error:
            assert error.code == "EVALUATION_BUDGET_EXHAUSTED" and not error.transient
            return None

    with ThreadPoolExecutor(max_workers=12) as executor:
        identifiers = [value for value in executor.map(attempt, range(30)) if value is not None]
    snapshot = budget.snapshot()
    assert len(identifiers) == len(set(identifiers)) == 7
    assert snapshot["used_requests"] == 7 and snapshot["remaining_requests"] == 0
    assert sum(row["input_chars"] for row in snapshot["requests"]) == 70


def test_resume_preserves_deadline_limit_failed_and_unknown_reservations(tmp_path):
    path = tmp_path / "budget.sqlite"
    original = EvaluationBudget(path, max_requests=2, max_seconds=30, max_input_chars=20)
    identifier, _ = original.reserve("known-failure", "draft", 5)
    original.finish(identifier, "failed", {"input_tokens": None, "output_tokens": None})
    original.reserve("unknown-after-interruption", "draft", 5)
    frozen = original.snapshot()
    reopened = EvaluationBudget(path, max_requests=2, max_seconds=30, max_input_chars=20)
    assert reopened.snapshot() == frozen
    assert frozen["requests"][1]["outcome"] is None
    for changed in ({"max_requests": 3}, {"max_seconds": 31}, {"max_input_chars": 21}):
        with pytest.raises(ValueError, match="cannot change"):
            EvaluationBudget(path, **({"max_requests": 2, "max_seconds": 30, "max_input_chars": 20} | changed))
    with pytest.raises(TransportError):
        reopened.reserve("new", "draft", 1)
    assert reopened.snapshot()["used_requests"] == 2


@pytest.mark.parametrize("invalid", [-1, -100000, True, 1.5, None, "10"])
def test_reservation_rejects_invalid_character_count_without_credit(tmp_path, invalid):
    budget = EvaluationBudget(tmp_path / "budget.sqlite", max_input_chars=10)
    with pytest.raises(ValueError):
        budget.reserve("invalid", "plan", invalid)
    assert budget.snapshot()["used_requests"] == 0
    budget.reserve("fills-char-budget", "plan", 10)
    with pytest.raises(TransportError):
        budget.reserve("over-char-budget", "plan", 1)
    assert budget.snapshot()["used_requests"] == 1


def test_input_limit_and_expired_deadline_do_not_partially_reserve(tmp_path):
    budget = EvaluationBudget(tmp_path / "budget.sqlite", max_input_chars=10)
    with pytest.raises(TransportError):
        budget.reserve("too-big", "plan", 11)
    assert budget.snapshot()["used_requests"] == 0
    with sqlite3.connect(budget.path) as db:
        db.execute("UPDATE limits SET deadline=0 WHERE id=1")
    with pytest.raises(TransportError):
        budget.reserve("expired", "plan", 1)
    assert budget.snapshot()["expired"] and budget.snapshot()["used_requests"] == 0


def test_transport_retry_and_schema_repair_each_reserve_before_physical_call(tmp_path):
    model, client, budget, trace = traced(tmp_path,
        TransportError("LOCAL_TRANSIENT", transient=True), response("not-json"), response(), cap=3)
    try:
        result, usage = model.complete("plan", {"question": "明确计划"})
        assert result["queries"] == ["计划"]
        assert usage["transport_retries"] == usage["schema_retries"] == 1
        assert client.calls == budget.snapshot()["used_requests"] == 3
        trial_usage = trace.trial_usage("offline-trial")
        assert trial_usage["physical_requests"] == 3
        assert trial_usage["input_tokens"] is None and trial_usage["output_tokens"] is None
        assert trial_usage["known_input_tokens"] == 24 and trial_usage["known_output_tokens"] == 16
        assert trial_usage["unknown_usage"] and trial_usage["cost_usd"] is None
        assert len(json.loads((trace.directory / "model-calls.json").read_text())) == 1
    finally:
        trace.close()


def test_budget_denial_stops_provider_internal_retry_before_network(tmp_path):
    model, client, budget, trace = traced(tmp_path, response("not-json"), response(), cap=1)
    try:
        with pytest.raises(ModelError) as error:
            model.complete("plan", {"question": "明确计划"})
        assert error.value.code == "EVALUATION_BUDGET_EXHAUSTED"
        assert client.calls == budget.snapshot()["used_requests"] == 1
        assert json.loads((trace.directory / "model-calls.json").read_text())[0]["outcome"] == "failed"
    finally:
        trace.close()


def test_trace_redacts_payload_output_and_json_escaped_secrets(tmp_path):
    secret = 'secret-quote"-backslash\\-end'
    text = json.dumps({"queries": ["计划"], "rationale": secret})
    model, _, _, trace = traced(tmp_path, response(text), secrets=(secret,))
    try:
        model.complete("plan", {"question": secret})
        calls = json.loads((trace.directory / "model-calls.json").read_text())
        transport = json.loads((trace.directory / "transport/0001.json").read_text())
        assert calls[0]["payload"]["question"] == "[REDACTED]"
        assert calls[0]["output"]["rationale"] == "[REDACTED]"
        assert secret not in json.dumps(calls, ensure_ascii=False)
        assert secret not in transport["messages"][1]["content"]
        assert secret not in transport["response_content"]
        # Provider response text itself is JSON: decode once more to check actual content.
        assert json.loads(transport["response_content"])["rationale"] == "[REDACTED]"
    finally:
        trace.close()


def test_failed_trace_does_not_persist_raw_exception_or_release_budget(tmp_path):
    model, _, budget, trace = traced(tmp_path, RuntimeError("private-provider-body"))
    try:
        with pytest.raises(ModelError):
            model.complete("plan", {"question": "计划"})
        stored = (trace.directory / "model-calls.json").read_text()
        assert "private-provider-body" not in stored
        assert budget.snapshot()["used_requests"] == 1
        assert trace.trial_usage("offline-trial")["input_tokens"] is None
    finally:
        trace.close()


def test_rejected_unobservable_trace_does_not_mutate_model(tmp_path):
    model = FakeModel()
    original = model.complete
    with pytest.raises(ValueError, match="observable"):
        JourneyTrace(model, tmp_path / "trace", EvaluationBudget(tmp_path / "budget.sqlite"))
    assert model.complete == original


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX real-time alarm")
def test_deadline_interrupt_restores_handler_and_preserves_reservation(tmp_path):
    class SlowClient:
        def invoke(self, messages):
            time.sleep(.2)
            return response()

    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=SlowClient())
    budget = EvaluationBudget(tmp_path / "budget.sqlite")
    with sqlite3.connect(budget.path) as db:
        db.execute("UPDATE limits SET deadline=? WHERE id=1", (time.time() + .04,))
    trace = JourneyTrace(model, tmp_path / "trace", budget)
    trace.trial_id = "deadline-trial"
    original_handler = signal.getsignal(signal.SIGALRM)
    try:
        with pytest.raises(ModelError) as error:
            model.complete("plan", {"question": "计划"})
        assert error.value.code == "EVALUATION_DEADLINE"
        assert budget.snapshot()["used_requests"] == 1
        assert trace.trial_usage("deadline-trial")["unknown_usage"]
        assert signal.getsignal(signal.SIGALRM) == original_handler
        assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    finally:
        trace.close()


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX real-time alarm")
def test_nested_deadline_does_not_extend_preexisting_alarm():
    old_handler = signal.getsignal(signal.SIGALRM)
    signal.signal(signal.SIGALRM, lambda *_: None)
    signal.setitimer(signal.ITIMER_REAL, 1)
    try:
        with _deadline(.5):
            time.sleep(.05)
        remaining, _ = signal.getitimer(signal.ITIMER_REAL)
        assert 0 < remaining < .98
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
