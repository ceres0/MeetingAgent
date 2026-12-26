"""MiMo contract tests exercise the real SDK serialization, never a live API."""

import json
from collections import deque
from contextlib import contextmanager

import httpx
import pytest
from langchain_openai import ChatOpenAI

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.provider import MiMoModel, ModelError, make_model
from meeting_agent.retrieval import chunk_transcript

KEY = "mimo-fixture-secret"
PRIVATE = "private-provider-response-must-not-enter-telemetry"
PLAN = {"queries": ["发布时间"], "aspects": [], "rationale": "查找会议中的明确决定"}
REVIEW = {"assessment": "complete", "missing_aspects": [], "issues": [], "rationale": "证据充分"}


def settings(**overrides):
    return Settings(_env_file=None, **{
        "provider": "mimo", "mimo_api_key": KEY,
        "api_key": "deepseek-other-key", "codex_api_key": "openai-other-key",
        "thinking": "enabled", "reasoning_effort": "high", "max_output_tokens": 512,
        **overrides,
    })


def completion(content, *, finish_reason="stop", input_tokens=13, output_tokens=7):
    return httpx.Response(200, json={
        "id": "mimo-fixture", "object": "chat.completion", "created": 0,
        "model": "mimo-v2.6-pro",
        "choices": [{"index": 0, "message": {
            "role": "assistant",
            "content": content if isinstance(content, str) else json.dumps(content),
            "reasoning_content": PRIVATE,
        }, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens,
                  "total_tokens": input_tokens + output_tokens},
    })


def error(status):
    return httpx.Response(status, json={"error": {"message": PRIVATE + KEY,
                                                  "type": "fixture_error"}})


@contextmanager
def wire_model(monkeypatch, responses, *, config=None):
    """Inject only an HTTP transport into the production model constructor."""
    replies = deque(responses)
    seen = []

    def handle(request):
        seen.append({"url": str(request.url), "authorization": request.headers["authorization"],
                     "body": json.loads(request.content)})
        assert replies, "unexpected extra HTTP request"
        return replies.popleft()

    original = ChatOpenAI.__init__
    with httpx.Client(transport=httpx.MockTransport(handle)) as client, monkeypatch.context() as patch:
        def initialize(instance, *args, **kwargs):
            original(instance, *args, **kwargs, http_client=client)

        patch.setattr(ChatOpenAI, "__init__", initialize)
        yield make_model(config or settings()), seen


@pytest.mark.parametrize("thinking", ["enabled", "disabled"])
def test_production_request_uses_mimo_credentials_and_supported_wire_fields(monkeypatch, thinking):
    with wire_model(monkeypatch, [completion(PLAN)], config=settings(mimo_thinking=thinking)) as (model, seen):
        data, usage = model.complete("plan", {"question": "何时发布？"})
        assert isinstance(model, MiMoModel)
        assert model.client.bound.max_retries == 0
    assert data == PLAN
    assert len(seen) == 1
    assert seen[0]["url"] == "https://api.xiaomimimo.com/v1/chat/completions"
    assert seen[0]["authorization"] == f"Bearer {KEY}"
    body = seen[0]["body"]
    assert body["model"] == "mimo-v2.6-pro"
    assert body["max_completion_tokens"] == 512
    assert body["thinking"] == {"type": thinking}
    assert body["response_format"] == {"type": "json_object"}
    assert "max_tokens" not in body and "reasoning_effort" not in body
    assert usage["provider"] == "mimo"
    assert usage["configured_thinking"] == usage["effective_thinking"] == thinking
    assert usage["input_tokens"] == 13 and usage["output_tokens"] == 7
    assert usage["unknown_usage"] is False
    assert PRIVATE not in json.dumps(usage) and KEY not in json.dumps(usage)


def test_missing_mimo_key_does_not_use_other_providers_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-openai-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ambient-deepseek-secret")
    with pytest.raises(ValueError, match="MIMO_API_KEY is required") as raised:
        make_model(settings(mimo_api_key=""))
    assert "secret" not in str(raised.value)


def test_http_429_has_one_shared_retry_and_accounts_for_success(monkeypatch):
    sleeps = []
    monkeypatch.setattr("meeting_agent.provider.time.sleep", sleeps.append)
    with wire_model(monkeypatch, [error(429), completion(PLAN)]) as (model, seen):
        data, usage = model.complete("plan", {"question": "发布？"})
    assert data == PLAN
    assert len(seen) == usage["requests"] == 2
    assert usage["transport_retries"] == 1 and sleeps == [0.25]
    assert usage["input_tokens"] == 13 and usage["output_tokens"] == 7
    assert usage["unknown_usage"] is True
    assert PRIVATE not in json.dumps(usage) and KEY not in json.dumps(usage)


@pytest.mark.parametrize("status,count,code", [
    (401, 1, "PROVIDER_REQUEST_REJECTED"), (429, 2, "PROVIDER_TRANSIENT_ERROR"),
])
def test_http_errors_are_bounded_and_sanitized(monkeypatch, status, count, code):
    monkeypatch.setattr("meeting_agent.provider.time.sleep", lambda _seconds: None)
    with wire_model(monkeypatch, [error(status) for _ in range(count)]) as (model, seen):
        with pytest.raises(ModelError) as raised:
            model.complete("plan", {})
    assert raised.value.code == code
    assert len(seen) == raised.value.usage["requests"] == count
    assert raised.value.usage["transport_retries"] == count - 1
    assert raised.value.usage["schema_retries"] == 0
    assert PRIVATE not in str(raised.value) and KEY not in str(raised.value)
    assert PRIVATE not in json.dumps(raised.value.usage) and KEY not in json.dumps(raised.value.usage)


@pytest.mark.parametrize("repaired", [True, False])
def test_json_repair_is_bounded_and_accounts_for_every_response(monkeypatch, repaired):
    responses = [completion(PRIVATE), completion(PLAN if repaired else PRIVATE)]
    with wire_model(monkeypatch, responses) as (model, seen):
        if repaired:
            data, usage = model.complete("plan", {})
            assert data == PLAN
        else:
            with pytest.raises(ModelError, match="MODEL_SCHEMA_INVALID") as raised:
                model.complete("plan", {})
            usage = raised.value.usage
    assert len(seen) == usage["requests"] == 2
    assert usage["schema_retries"] == 1 and usage["transport_retries"] == 0
    assert usage["input_tokens"] == 26 and usage["output_tokens"] == 14
    assert usage["finish_reasons"] == ["stop", "stop"]
    assert PRIVATE not in json.dumps(usage)
    assert PRIVATE not in json.dumps(seen)


@pytest.mark.parametrize("stage", ["draft", "review"])
def test_truncation_recovery_preserves_credentials_endpoint_budget_and_evidence(monkeypatch, stage):
    answer = {"answer": [{"text": "周五发布", "citations": [{"chunk_id": "one", "quote": "原文确认周五发布"}]}]}
    valid = answer if stage == "draft" else {key: value for key, value in REVIEW.items() if key != "issues"}
    payload = {"question": "发布时间？", "evidence": [{"chunk_id": "one", "text": "原文确认周五发布"}]}
    config = settings(mimo_thinking="enabled", mimo_base_url="https://fixture.invalid/mimo/v1")
    with wire_model(monkeypatch, [completion(PRIVATE, finish_reason="length", output_tokens=512),
                                 completion(valid)], config=config) as (model, seen):
        _, usage = model.complete(stage, payload)
    assert len(seen) == usage["requests"] == 2
    assert usage["truncation_retries"] == 1
    assert usage["configured_thinking"] == "enabled" and usage["effective_thinking"] == "disabled"
    assert usage["recovery_mode"] == "non_thinking_compact"
    assert usage["input_tokens"] == 26 and usage["output_tokens"] == 519
    assert usage["finish_reasons"] == ["length", "stop"]
    before, after = [request["body"] for request in seen]
    assert before["thinking"] == {"type": "enabled"} and after["thinking"] == {"type": "disabled"}
    assert set(before) == set(after)
    for request in seen:
        assert request["url"] == "https://fixture.invalid/mimo/v1/chat/completions"
        assert request["authorization"] == f"Bearer {KEY}"
        assert request["body"]["max_completion_tokens"] == 512
        assert request["body"]["response_format"] == {"type": "json_object"}
        assert "max_tokens" not in request["body"] and "reasoning_effort" not in request["body"]
        human = request["body"]["messages"][1]["content"]
        assert json.loads(human)["evidence"] == payload["evidence"]
        assert PRIVATE not in json.dumps(request)


@pytest.mark.parametrize("stage,count", [("plan", 1), ("draft", 2), ("review", 2)])
def test_repeated_truncation_cannot_increase_budget_or_retry_indefinitely(monkeypatch, stage, count):
    with wire_model(monkeypatch, [completion(PRIVATE, finish_reason="length", output_tokens=512)
                                 for _ in range(count)]) as (model, seen):
        with pytest.raises(ModelError, match="MODEL_OUTPUT_TRUNCATED") as raised:
            model.complete(stage, {})
    usage = raised.value.usage
    assert len(seen) == usage["requests"] == count
    assert usage["truncation_retries"] == count - 1
    assert usage["output_tokens"] == 512 * count
    assert usage["unknown_usage"] is False
    assert all(request["body"]["max_completion_tokens"] == 512 for request in seen)


def test_mimo_evidence_selections_resolve_to_unchanged_original_quotes(monkeypatch):
    source = "负责人小林将在周五完成上线检查。\r\n"
    evidence = [chunk.model_dump() for chunk in chunk_transcript("meeting-mimo", source)]
    units = build_evidence_units(evidence)
    selected = {"response": {"kind": "answer"},
                "answer": [{"text": "小林负责周五完成上线检查", "evidence_ids": [units[0]["unit_id"]]}]}
    with wire_model(monkeypatch, [completion(selected)]) as (model, seen):
        data, usage = model.complete("draft", {"question": "谁负责检查？", "evidence": evidence,
                                                "evidence_units": units})
    assert data["response"]["kind"] == "answer"
    assert data["answer"][0]["citations"] == [{"chunk_id": units[0]["chunk_id"], "quote": source}]
    assert usage["schema_retries"] == 0
    submitted = json.loads(seen[0]["body"]["messages"][1]["content"])
    assert "evidence" not in submitted
    assert set(submitted["evidence_units"][0]) == {"unit_id", "quote", "source_start"}


def test_mimo_anchored_review_repairs_criticism_that_only_quotes_source_evidence(monkeypatch):
    bad = {**REVIEW, "issues": [{"code": "contradiction", "detail": "源文细节没有出现在答复中",
                                 "claim_index": 0, "assertion_quote": "源文提到电视界面"}]}
    payload = {"question": "谁负责？", "review_contract": "anchored-issues-v2",
               "draft": {"answer": [{"text": "小林负责检查", "citations": [{"quote": "源文提到电视界面"}]}]},
               "response": {"kind": "answer"}, "evidence": [{"text": "源文提到电视界面"}]}
    with wire_model(monkeypatch, [completion(bad), completion(REVIEW)]) as (model, seen):
        data, usage = model.complete("review", payload)
    assert data == REVIEW
    assert len(seen) == 2 and usage["schema_retries"] == 1
    assert usage["schema_diagnostics"][0]["error"] == "review_anchor_invalid"
