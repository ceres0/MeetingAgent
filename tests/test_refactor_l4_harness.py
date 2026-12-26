"""Offline checks for the real-model evaluator's limits and observation boundary.

Production StructuredModel parsing/retries run against an in-process client;
these tests never call a provider and are not L4 semantic evidence.
"""

import importlib.util
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from meeting_agent.config import Settings
from meeting_agent.model_transport import TransportError
from meeting_agent.provider import DeepSeekModel, ModelError

_SPEC = importlib.util.spec_from_file_location(
    "refactor_l4_harness", Path(__file__).resolve().parents[1] / "scripts/refactor_l4.py"
)
l4 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(l4)


class LocalClient:
    def __init__(self, *results):
        self.results = list(results)
        self.messages = []

    def invoke(self, messages):
        self.messages.append(list(messages))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def response(*, rationale="source-only retrieval plan", metadata=None):
    return SimpleNamespace(
        content=json.dumps({"queries": ["测试记录"], "aspects": [], "rationale": rationale}, ensure_ascii=False),
        usage_metadata={"input_tokens": 12, "output_tokens": 8},
        response_metadata=metadata or {"model": "local-test-model", "finish_reason": "stop"},
    )


def traced_model(tmp_path, *results, cap=5, secrets=()):
    client = LocalClient(*results)
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek"), client=client)
    budget = l4.GlobalBudget(tmp_path / "budget.db", attempts=cap)
    trace = l4.Trace(model, budget, tmp_path / "reports", secrets)
    trace.trial = "offline-harness"
    return model, client, budget, trace


def test_global_budget_cap_is_atomic_across_connections(tmp_path):
    budget = l4.GlobalBudget(tmp_path / "budget.db", attempts=5)

    def reserve(number):
        try:
            return budget.reserve(f"trial-{number}", "extract_window", 10)
        except TransportError as exc:
            assert exc.code == "L4_GLOBAL_BUDGET_EXHAUSTED"
            assert not exc.transient
            return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reserve, range(24)))
    reserved = [identifier for identifier in results if identifier is not None]
    assert len(reserved) == len(set(reserved)) == 5
    snapshot = budget.snapshot()
    assert snapshot["used"] == 5 and snapshot["remaining"] == 0
    assert snapshot["input_chars_reserved"] == 50


def test_global_budget_restart_and_failed_attempt_never_refund(tmp_path):
    path = tmp_path / "budget.db"
    original = l4.GlobalBudget(path, attempts=2, seconds=30, input_chars=20)
    first = original.reserve("first", "draft", 5)
    original.finish(first, {"outcome": "failed", "error_code": "UNKNOWN_EXTERNAL_OUTCOME"})
    original.reserve("second", "draft", 5)  # Simulate a crash before finish.
    reopened = l4.GlobalBudget(path, attempts=999, seconds=9999, input_chars=999999)
    snapshot = reopened.snapshot()
    assert snapshot["limits"] == original.snapshot()["limits"]
    assert snapshot["limits"]["attempts"] == 2
    assert snapshot["limits"]["input_chars"] == 20
    assert snapshot["attempts"][0]["result"]["outcome"] == "failed"
    assert snapshot["attempts"][1]["result"] is None
    with pytest.raises(TransportError, match="L4_GLOBAL_BUDGET_EXHAUSTED"):
        reopened.reserve("third", "review_batch", 1)
    assert reopened.snapshot()["used"] == 2


@pytest.mark.parametrize("limit", ["input_chars", "deadline"])
def test_global_budget_other_limits_stop_before_reservation(tmp_path, limit):
    budget = l4.GlobalBudget(tmp_path / "budget.db", input_chars=10)
    if limit == "deadline":
        with sqlite3.connect(budget.path) as db:
            db.execute("UPDATE limits SET deadline=0 WHERE id=1")
        requested_chars = 1
    else:
        requested_chars = 11
    with pytest.raises(TransportError, match="L4_GLOBAL_BUDGET_EXHAUSTED"):
        budget.reserve("trial", "draft", requested_chars)
    assert budget.snapshot()["used"] == 0


def test_trace_delegates_to_real_adapter_and_records_usage(tmp_path):
    model, client, budget, trace = traced_model(tmp_path, response())
    output, usage = model.complete("plan", {"question": "整理测试记录"})
    assert output["queries"] == ["测试记录"]
    assert usage["requests"] == 1 and usage["input_tokens"] == 12
    assert len(client.messages) == 1
    assert budget.snapshot()["used"] == 1
    attempt = budget.snapshot()["attempts"][0]
    assert attempt["trial"] == "offline-harness" and attempt["stage"] == "plan"
    assert attempt["result"]["outcome"] == "completed"
    wire = json.loads((trace.output / "transport/0001.json").read_text())
    assert wire["messages"][1]["content"] == json.dumps({"question": "整理测试记录"}, ensure_ascii=False)
    assert wire["usage_metadata"] == {"input_tokens": 12, "output_tokens": 8}
    assert json.loads((trace.output / "model-calls.json").read_text())[0]["outcome"] == "completed"


def test_trace_charges_transport_retry_separately(tmp_path, monkeypatch):
    monkeypatch.setattr("meeting_agent.provider.time.sleep", lambda _: None)
    model, client, budget, trace = traced_model(
        tmp_path, TransportError("PROVIDER_TRANSIENT_ERROR", transient=True), response()
    )
    _, usage = model.complete("plan", {"question": "测试记录"})
    assert usage["requests"] == 2 and usage["transport_retries"] == 1
    assert len(client.messages) == budget.snapshot()["used"] == 2
    assert [row["result"]["outcome"] for row in budget.snapshot()["attempts"]] == ["failed", "completed"]
    assert len(trace.calls) == 1  # Logical calls and physical attempts are distinct.


def test_trace_global_budget_prevents_schema_retry_from_reaching_client(tmp_path):
    malformed = SimpleNamespace(content="{}", usage_metadata=None, response_metadata={})
    model, client, budget, trace = traced_model(tmp_path, malformed, response(), cap=1)
    with pytest.raises(ModelError, match="L4_GLOBAL_BUDGET_EXHAUSTED"):
        model.complete("plan", {"question": "测试记录"})
    assert len(client.messages) == budget.snapshot()["used"] == 1
    assert trace.calls[0]["error_code"] == "L4_GLOBAL_BUDGET_EXHAUSTED"
    assert trace.calls[0]["usage"]["schema_retries"] == 1


def test_trace_error_has_no_raw_exception_details_and_no_refund(tmp_path):
    sensitive_message = "do-not-persist-private-error-body"
    model, client, budget, trace = traced_model(tmp_path, RuntimeError(sensitive_message))
    with pytest.raises(ModelError, match="PROVIDER_CLIENT_ERROR"):
        model.complete("plan", {"question": "测试记录"})
    assert len(client.messages) == budget.snapshot()["used"] == 1
    assert budget.snapshot()["attempts"][0]["result"]["error_code"] == "RuntimeError"
    assert trace.calls[0]["error_code"] == "PROVIDER_CLIENT_ERROR"
    assert sensitive_message not in (trace.output / "model-calls.json").read_text()
    assert sensitive_message not in (trace.output / "budget.json").read_text()


def test_trace_redacts_known_secrets_and_omits_reasoning_metadata(tmp_path):
    secret = "test-not-a-real-key-123456"
    hidden_reasoning = "private-reasoning-must-not-be-serialized"
    model, _, _, trace = traced_model(tmp_path, response(rationale=secret, metadata={
        "model": "local-test-model", "finish_reason": "stop",
        "reasoning_content": hidden_reasoning, "headers": {"Authorization": secret},
    }), secrets=[secret])
    model.complete("plan", {"question": "测试记录", "test_marker": secret})
    for path in trace.output.rglob("*.json"):
        saved = path.read_text()
        assert secret not in saved
        assert hidden_reasoning not in saved
        json.loads(saved)
    transport = (trace.output / "transport/0001.json").read_text()
    assert "[REDACTED]" in transport
    assert "Authorization" not in transport and "reasoning_content" not in transport


def test_meeting_input_uses_only_allowlisted_source_and_metadata():
    marker = "GOLD-MUST-NEVER-ENTER-MODEL-INPUT"
    source = "[10:00] 小王：测试记录我来整理。\n[10:01] 主持人：确认。"
    fixture = {"title": "合成会议", "source_text": source,
               "meeting_datetime": "2026-10-07T10:00:00+08:00", "meeting_timezone": "Asia/Shanghai",
               "expected_facts": {"gold": marker}, "notes": marker,
               "human_revision_example": {"owner": marker}, "queries": [marker],
               "test_secret_marker": marker, "source_revision": marker}
    value = l4.meeting_input(fixture, {"expected_facts": marker}).model_dump(mode="json")
    assert marker not in json.dumps(value, ensure_ascii=False)
    assert value["transcript"] == source
    assert value["meeting_date"] == "2026-10-07"
    assert value["meeting_timezone"] == "Asia/Shanghai"
    assert [segment["speaker"] for segment in value["segments"]] == ["小王", "主持人"]
    for segment in value["segments"]:
        assert segment["speaker"] in source[segment["char_start"]:segment["char_end"]]
    assert l4.meeting_input(fixture, {"missing_date": True}).meeting_date is None
