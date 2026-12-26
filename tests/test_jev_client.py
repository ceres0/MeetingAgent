import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from meeting_agent.jev_client import JEV_ENDPOINT, JevError, OpenRouterJevClient


def settings(**overrides):
    values = {
        "jev_api_key": SecretStr("jev-only-test-key"),
        "jev_model": "typesafe/jev-1.13",
        "jev_timeout_seconds": 5,
        "jev_max_state_chars": 24000,
        "api_key": SecretStr("never-use-generative-provider-key"),
    }
    return SimpleNamespace(**(values | overrides))


QUESTIONS = {"supported": {"type": "noul", "instructions": "Does the evidence support the claim?"}}
STATE = {"evidence": "下周再决定。", "claim": "已经批准。"}


def response_payload(**overrides):
    return {
        "id": "fixture",
        "model": "typesafe/jev-1.13-20260917",
        "provider": "TypeSafe",
        "answers": {"supported": {"type": "noul", "noul": 0.04}},
        "usage": {"input_tokens": 476, "output_tokens": 20, "cost": 0.000019992},
    } | overrides


def test_wire_contract_and_dedicated_key_and_actual_billing():
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json=response_payload())

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        result, usage = OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
        assert not http_client.is_closed
    request = seen[0]
    assert str(request.url) == JEV_ENDPOINT
    assert request.headers["authorization"] == "Bearer jev-only-test-key"
    assert json.loads(request.content) == {
        "model": "typesafe/jev-1.13", "state": STATE, "questions": QUESTIONS,
    }
    assert result["supported"]["noul"] == 0.04
    assert usage["model"] == "typesafe/jev-1.13-20260917"
    assert usage["requests"] == 1
    assert usage["retries"] == 0
    assert usage["input_tokens"] == 476
    assert usage["output_tokens"] == 20
    assert usage["cost_usd"] == 0.000019992
    assert usage["cost_known"] is True
    assert usage["unknown_usage"] is False
    assert usage["latency_ms"] >= 0


@pytest.mark.parametrize("answers", [
    {},
    {"supported": {"type": "noul", "noul": True}},
    {"supported": {"type": "noul", "noul": "0.99"}},
    {"supported": {"type": "noul", "noul": -0.1}},
    {"supported": {"type": "noul", "noul": 1.01}},
    {"supported": {"type": "choice", "choice": "yes"}},
    {"supported": {"type": "noul", "noul": 0.5, "explanation": "untrusted"}},
    {"supported": {"type": "noul", "noul": 0.5}, "extra": {"type": "noul", "noul": 0.2}},
])
def test_invalid_answers_preserve_billed_usage_without_retry(answers):
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json=response_payload(answers=answers)),
    )) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert raised.value.code == "JEV_RESPONSE_INVALID"
    assert raised.value.usage["requests"] == 1
    assert raised.value.usage["input_tokens"] == 476
    assert raised.value.usage["cost_usd"] == 0.000019992


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_probability_is_rejected(value):
    data = json.dumps(response_payload()).replace('"noul": 0.04', f'"noul": {value}')
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, content=data),
    )) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert raised.value.code == "JEV_RESPONSE_INVALID"


def test_unknown_price_or_tokens_are_not_zero_cost():
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json=response_payload(usage={"output_tokens": 20})),
    )) as http_client:
        _, usage = OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert usage["input_tokens"] is None
    assert usage["output_tokens"] == 20
    assert usage["cost_usd"] is None
    assert usage["known_cost_usd"] == 0
    assert usage["cost_known"] is False
    assert usage["unknown_usage"] is True


def test_one_transient_retry_retains_known_bill_and_unknown_attempt(monkeypatch):
    monkeypatch.setattr("meeting_agent.jev_client.time.sleep", lambda _: None)
    replies = iter([
        httpx.Response(503, json={"error": {"message": "sensitive-body"}}),
        httpx.Response(200, json=response_payload()),
    ])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies))) as http_client:
        _, usage = OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert usage["requests"] == 2
    assert usage["retries"] == 1
    assert usage["cost_usd"] is None
    assert usage["input_tokens"] is None
    assert usage["known_input_tokens"] == 476
    assert usage["known_cost_usd"] == 0.000019992
    assert "sensitive-body" not in json.dumps(usage)


def test_retry_accounts_for_bill_on_both_attempts(monkeypatch):
    monkeypatch.setattr("meeting_agent.jev_client.time.sleep", lambda _: None)
    replies = iter([
        httpx.Response(503, json=response_payload()),
        httpx.Response(200, json=response_payload()),
    ])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies))) as http_client:
        _, usage = OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert usage["requests"] == 2
    assert usage["input_tokens"] == 952
    assert usage["cost_usd"] == pytest.approx(0.000039984)


def test_network_retry_is_bounded_and_error_is_sanitized(monkeypatch):
    monkeypatch.setattr("meeting_agent.jev_client.time.sleep", lambda _: None)
    calls = []

    def handle(request):
        calls.append(request)
        raise httpx.ReadTimeout("jev-only-test-key and confidential meeting text", request=request)

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert len(calls) == 2
    assert raised.value.code == "JEV_TRANSPORT_ERROR"
    assert raised.value.usage["cost_usd"] is None
    assert raised.value.usage["unknown_usage"] is True
    assert "confidential" not in str(raised.value)
    assert "jev-only-test-key" not in json.dumps(raised.value.usage)


@pytest.mark.parametrize("status,code", [(401, "JEV_AUTH_ERROR"), (402, "JEV_CREDITS_ERROR"), (400, "JEV_HTTP_ERROR")])
def test_nontransient_failure_does_not_retry_or_leak_body(status, code):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "secret-error-body"}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert len(calls) == 1
    assert raised.value.code == code
    assert "secret-error-body" not in str(raised.value)


def test_redirect_is_not_followed_even_if_injected_client_allows_redirects():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "https://elsewhere.invalid/collect"})

    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert len(calls) == 1
    assert raised.value.code == "JEV_HTTP_ERROR"


@pytest.mark.parametrize("configuration,state,questions,code", [
    ({"jev_api_key": SecretStr("")}, STATE, QUESTIONS, "JEV_API_KEY_MISSING"),
    ({"jev_model": "other/generative-model"}, STATE, QUESTIONS, "JEV_MODEL_INVALID"),
    ({"jev_model": "typesafe/jev-router"}, STATE, QUESTIONS, "JEV_MODEL_INVALID"),
    ({"jev_max_state_chars": 3}, STATE, QUESTIONS, "JEV_STATE_TOO_LARGE"),
    ({}, STATE, {}, "JEV_REQUEST_INVALID"),
    ({}, STATE, {"x": {"type": "choice", "instructions": "pick"}}, "JEV_REQUEST_INVALID"),
    ({}, {"value": float("nan")}, QUESTIONS, "JEV_REQUEST_INVALID"),
])
def test_preflight_failure_makes_no_request(configuration, state, questions, code):
    def handle(_):
        pytest.fail("preflight failure must not send a request")

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(**configuration), client=http_client).evaluate(state, questions)
    assert raised.value.code == code
    assert raised.value.usage["requests"] == 0
    assert raised.value.usage["cost_usd"] == 0
    assert raised.value.usage["cost_known"] is True


def test_owned_client_is_closed_on_failure(monkeypatch):
    http_client = httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(401, json={"error": {"message": "denied"}}),
    ))
    monkeypatch.setattr("meeting_agent.jev_client.httpx.Client", lambda: http_client)
    with pytest.raises(JevError):
        OpenRouterJevClient(settings()).evaluate(STATE, QUESTIONS)
    assert http_client.is_closed


def test_unknown_transport_exception_is_sanitized():
    def handle(_):
        raise RuntimeError("secret-transport-value")

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        with pytest.raises(JevError) as raised:
            OpenRouterJevClient(settings(), client=http_client).evaluate(STATE, QUESTIONS)
    assert "secret-transport-value" not in str(raised.value)
    assert raised.value.usage["unknown_usage"] is True
