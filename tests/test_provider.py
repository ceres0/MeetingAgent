import json

import httpx
import pytest
from langchain_core.messages import AIMessage
from openai import LengthFinishReasonError
from openai.types.chat import ChatCompletion

from meeting_agent.config import Settings
from meeting_agent.provider import DeepSeekModel, ModelError


class Responses:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return AIMessage(content=value, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


def settings():
    return Settings(_env_file=None, provider="deepseek", api_key="test-only-value")


def test_schema_repair_is_bounded_and_accounts_for_both_responses():
    client = Responses("not json", json.dumps({"queries": ["灰度上线"], "rationale": "查证"}))
    data, usage = DeepSeekModel(settings(), client=client).complete("plan", {"question": "上线"})
    assert data["queries"] == ["灰度上线"]
    assert usage["requests"] == 2
    assert usage["schema_retries"] == 1
    assert usage["input_tokens"] == 20
    assert usage["output_tokens"] == 10


def test_schema_failure_never_returns_an_unvalidated_draft():
    client = Responses('{"actions":"wrong type"}', '{"actions":"wrong again"}')
    with pytest.raises(ModelError) as raised:
        DeepSeekModel(settings(), client=client).complete("draft", {})
    assert raised.value.code == "MODEL_SCHEMA_INVALID"
    assert raised.value.usage["requests"] == 2
    assert client.calls == 2


def test_exception_text_and_secret_never_escape():
    secret = "sk-test-sensitive-provider-error"
    client = Responses(RuntimeError(secret))
    with pytest.raises(ModelError) as raised:
        DeepSeekModel(settings(), client=client).complete("plan", {})
    assert secret not in str(raised.value)
    assert secret not in json.dumps(raised.value.usage)
    assert raised.value.usage["unknown_usage"] is True


def test_settings_keep_secrets_out_of_repr_and_reject_credentials_in_url():
    value = settings()
    assert "test-only-value" not in repr(value)
    with pytest.raises(ValueError):
        Settings(_env_file=None, base_url="https://user:password@example.com")
    with pytest.raises(ValueError):
        Settings(_env_file=None, api_tokens={"one": "duplicate-token-0123", "two": "duplicate-token-0123"})


@pytest.mark.parametrize("configuration", [
    {"api_tokens": {"": "sensitive-config-value-123456"}},
    {"base_url": "https://user:sensitive-config-value-123456@example.com"},
])
def test_invalid_configuration_error_does_not_echo_secret_inputs(configuration):
    with pytest.raises(ValueError) as raised:
        Settings(_env_file=None, **configuration)
    assert "sensitive-config-value-123456" not in str(raised.value)


def test_actual_langchain_http_payload_uses_deepseek_wire_contract():
    """Exercise the real LangChain + OpenAI SDK serialization, not a fake adapter."""
    seen = []

    def handle(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={
            "id": "fixture", "object": "chat.completion", "created": 0, "model": "deepseek-v4-pro",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"queries":["上线"],"rationale":"查证"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })

    from langchain_openai import ChatOpenAI

    config = settings().model_copy(update={"thinking": "enabled", "max_output_tokens": 1024})
    adapter = DeepSeekModel(config)
    # Recreate only the underlying client with MockTransport, preserving production parameters.
    params = adapter.client.bound.model_dump(exclude={"client", "async_client", "root_client", "root_async_client"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        adapter.client = ChatOpenAI(**params, api_key="fixture-only", http_client=http_client).bind(**adapter.client.kwargs)
        data, usage = adapter.complete("plan", {"question": "上线"})
    assert data["queries"] == ["上线"]
    assert usage["finish_reasons"] == ["stop"]
    path, payload = seen[0]
    assert path.endswith("/chat/completions")
    assert payload["max_tokens"] == 1024
    assert "max_completion_tokens" not in payload
    assert payload["thinking"] == {"type": "enabled"}
    assert payload["reasoning_effort"] == "high"
    assert payload["response_format"] == {"type": "json_object"}


def test_plan_sdk_length_failure_preserves_billable_usage_without_retry():
    completion = ChatCompletion.model_validate({
        "id": "truncated", "object": "chat.completion", "created": 0, "model": "fixture",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"actions":['}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 42, "completion_tokens": 4096, "total_tokens": 4138},
    })
    client = Responses(LengthFinishReasonError(completion=completion))
    with pytest.raises(ModelError) as raised:
        DeepSeekModel(settings(), client=client).complete("plan", {})
    assert raised.value.code == "MODEL_OUTPUT_TRUNCATED"
    assert raised.value.usage["input_tokens"] == 42
    assert raised.value.usage["output_tokens"] == 4096
    assert raised.value.usage["finish_reasons"] == ["length"]
    assert raised.value.usage["unknown_usage"] is False
    assert client.calls == 1
