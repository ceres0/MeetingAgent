"""Bounded generation recovery; all provider traffic uses local mock transport."""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, LengthFinishReasonError
from openai.types.chat import ChatCompletion
from pydantic import ValidationError

from meeting_agent.config import Settings
from meeting_agent.prompts import PROMPT_VERSION
from meeting_agent.provider import DeepSeekModel, FakeModel, ModelError
from meeting_agent.schemas import CoverageReview, Plan

DRAFT = {"answer": [], "actions": [], "uncertainties": ["Evidence missing"],
         "insufficient_evidence": True}
REVIEW = {"assessment": "incomplete", "missing_aspects": ["Reason for the decision"],
          "rationale": "The answer states the decision but omits its supported reason."}


def config():
    return Settings(_env_file=None, provider="deepseek", api_key="fixture-only",
                    thinking="enabled", max_output_tokens=1024)


def response(content, reason="stop", output_tokens=5):
    return AIMessage(content=content, response_metadata={"finish_reason": reason},
                     usage_metadata={"input_tokens": 10, "output_tokens": output_tokens,
                                     "total_tokens": 10 + output_tokens})


class Responses:
    def __init__(self, *values):
        self.values = iter(values)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(list(messages))
        value = next(self.values)
        if isinstance(value, Exception):
            raise value
        return value


def sdk_length():
    completion = ChatCompletion.model_validate({
        "id": "truncated", "object": "chat.completion", "created": 0, "model": "fixture",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"answer":['},
                     "finish_reason": "length"}],
        "usage": {"prompt_tokens": 20, "completion_tokens": 1024, "total_tokens": 1044},
    })
    return LengthFinishReasonError(completion=completion)


@pytest.mark.parametrize("stage,valid", [("draft", DRAFT), ("review", REVIEW)])
@pytest.mark.parametrize("length_kind", ["message", "sdk_error"])
def test_one_truncation_recovers_with_original_evidence_and_accumulated_usage(stage, valid, length_kind):
    initial = response('{"partial":', "length", 1024) if length_kind == "message" else sdk_length()
    client = Responses(initial, response(json.dumps(valid)))
    payload = {"question": "What changed and why?", "evidence": [{"text": "unchanged evidence"}]}
    data, usage = DeepSeekModel(config(), client=client).complete(stage, payload)
    assert data == valid
    assert len(client.calls) == usage["requests"] == 2
    assert client.calls[0][1].content == client.calls[1][1].content == json.dumps(payload, ensure_ascii=False)
    assert "partial" not in client.calls[1][0].content
    assert len(client.calls[1][0].content) > len(client.calls[0][0].content)
    assert usage["input_tokens"] == (20 if length_kind == "message" else 30)
    assert usage["output_tokens"] == 1029
    assert usage["truncation_retries"] == 1
    assert usage["schema_retries"] == usage["transport_retries"] == 0
    assert usage["configured_thinking"] == "enabled"
    assert usage["effective_thinking"] == "disabled"
    assert usage["recovery_mode"] == "non_thinking_compact"
    assert usage["finish_reasons"] == ["length", "stop"]
    assert usage["unknown_usage"] is False
    assert usage["prompt_version"] == PROMPT_VERSION


@pytest.mark.parametrize("stage", ["draft", "review"])
def test_second_truncation_fails_explicitly_without_third_request(stage):
    client = Responses(sdk_length(), sdk_length())
    with pytest.raises(ModelError) as caught:
        DeepSeekModel(config(), client=client).complete(stage, {})
    usage = caught.value.usage
    assert caught.value.code == "MODEL_OUTPUT_TRUNCATED"
    assert usage["requests"] == len(client.calls) == 2
    assert usage["truncation_retries"] == 1
    assert usage["input_tokens"] == 40
    assert usage["output_tokens"] == 2048
    assert usage["finish_reasons"] == ["length", "length"]
    assert usage["unknown_usage"] is False


def test_transport_schema_and_truncation_retries_share_a_six_request_bound(monkeypatch):
    monkeypatch.setattr("meeting_agent.provider.time.sleep", lambda _: None)

    def network_error():
        return APIConnectionError(request=httpx.Request("POST", "https://fixture.test/chat/completions"))

    client = Responses(network_error(), response("invalid json"),
                       network_error(), sdk_length(),
                       network_error(), response(json.dumps(DRAFT)))
    _, usage = DeepSeekModel(config(), client=client).complete("draft", {})
    assert len(client.calls) == usage["requests"] == 6
    assert usage["schema_retries"] == usage["truncation_retries"] == 1
    assert usage["transport_retries"] == 3
    assert usage["input_tokens"] == 40
    assert usage["output_tokens"] == 1034
    assert usage["unknown_usage"] is True


def test_schema_retry_is_not_reset_by_truncation_recovery():
    client = Responses(response("invalid json"), sdk_length(), response("invalid again"))
    with pytest.raises(ModelError) as caught:
        DeepSeekModel(config(), client=client).complete("draft", {})
    assert caught.value.code == "MODEL_SCHEMA_INVALID"
    assert caught.value.usage["requests"] == len(client.calls) == 3
    assert caught.value.usage["schema_retries"] == 1
    assert caught.value.usage["truncation_retries"] == 1


@pytest.mark.parametrize("stage,valid", [("draft", DRAFT), ("review", REVIEW)])
def test_recovery_wire_disables_thinking_omits_reasoning_and_keeps_token_budget(stage, valid):
    seen = []

    def handle(request):
        seen.append(json.loads(request.content))
        failed = len(seen) == 1
        return httpx.Response(200, json={
            "id": "fixture", "object": "chat.completion", "created": 0, "model": "fixture",
            "choices": [{"index": 0, "message": {"role": "assistant", "content":
                          '{"unfinished":' if failed else json.dumps(valid)},
                         "finish_reason": "length" if failed else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1024 if failed else 5,
                      "total_tokens": 1034 if failed else 15},
        })

    adapter = DeepSeekModel(config())
    params = adapter.client.bound.model_dump(exclude={"client", "async_client", "root_client", "root_async_client"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        adapter.client = ChatOpenAI(**params, api_key="fixture-only", http_client=http_client).bind(**adapter.client.kwargs)
        data, usage = adapter.complete(stage, {"question": "Why?", "evidence": [{"text": "source"}]})
    assert data == valid
    assert len(seen) == 2
    assert seen[0]["thinking"] == {"type": "enabled"}
    assert seen[0]["reasoning_effort"] == "high"
    assert seen[1]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in seen[1]
    assert seen[0]["max_tokens"] == seen[1]["max_tokens"] == 1024
    assert all("max_completion_tokens" not in item for item in seen)
    assert seen[0]["messages"][1] == seen[1]["messages"][1]
    assert usage["input_tokens"] == 20
    assert usage["output_tokens"] == 1029


def test_plan_defaults_and_coverage_contract_are_bounded():
    assert Plan(queries=["topic"], rationale="Find evidence").aspects == []
    for aspects in [["x"] * 7, ["x" * 161], [""]]:
        with pytest.raises(ValidationError):
            Plan(queries=["topic"], rationale="Find evidence", aspects=aspects)
        with pytest.raises(ValidationError):
            CoverageReview(assessment="incomplete", missing_aspects=aspects, rationale="Missing")
    with pytest.raises(ValidationError):
        CoverageReview(assessment="unknown", rationale="Cannot infer")
    with pytest.raises(ValidationError):
        CoverageReview(assessment="complete", rationale="x" * 601)


def test_fake_review_explicitly_is_not_a_model_quality_measurement():
    review, usage = FakeModel().complete("review", {"draft": DRAFT})
    assert review["assessment"] == "complete"
    assert "不衡量" in review["rationale"]
    assert usage["provider"] == "fake"
