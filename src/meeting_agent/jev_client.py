"""Bounded, Jev-only transport for OpenRouter's typed Decisions API.

This is deliberately separate from the generative model credentials and transport.
Missing billing data remains unknown, including on failed or retried requests.
"""

from __future__ import annotations

import json
import math
import re
import time
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from meeting_agent.config import Settings


JEV_ENDPOINT = "https://openrouter.ai/api/alpha/decisions"
_MODEL_PATTERN = re.compile(r"typesafe/jev-\d+(?:\.\d+){1,2}(?:-\d{8})?\Z")
_TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504, 524, 529}


def is_jev_model(model: object) -> bool:
    return isinstance(model, str) and (
        model == "~typesafe/jev-latest" or _MODEL_PATTERN.fullmatch(model) is not None
    )


class JevError(RuntimeError):
    """Safe error whose message never contains provider bodies or credentials."""

    def __init__(self, code: str, usage: dict[str, Any]):
        self.code = code
        self.usage = dict(usage)
        super().__init__(code)


class _Usage:
    def __init__(self, model: str):
        self.started = time.perf_counter()
        self.requested_model = model
        self.model = model
        self.requests = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self.input_known = True
        self.output_known = True
        self.cost_known = True

    def add(self, payload: object) -> None:
        usage = payload.get("usage") if isinstance(payload, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        if isinstance(payload, dict) and is_jev_model(payload.get("model")):
            self.model = payload["model"]
        for name in ("input_tokens", "output_tokens"):
            value = usage.get(name)
            valid = type(value) is int and value >= 0
            if valid:
                setattr(self, name, getattr(self, name) + value)
            else:
                setattr(self, name.replace("_tokens", "_known"), False)
        cost = usage.get("cost")
        if _finite_number(cost) and cost >= 0:
            self.cost += cost
        else:
            self.cost_known = False

    def snapshot(self) -> dict[str, Any]:
        return {
            "provider": "openrouter",
            "model": self.model,
            "requested_model": self.requested_model,
            "latency_ms": round((time.perf_counter() - self.started) * 1000, 3),
            "requests": self.requests,
            "retries": max(0, self.requests - 1),
            "input_tokens": self.input_tokens if self.input_known else None,
            "output_tokens": self.output_tokens if self.output_known else None,
            "cost_usd": self.cost if self.cost_known else None,
            "cost_known": self.cost_known,
            "unknown_usage": not (self.input_known and self.output_known and self.cost_known),
            "known_input_tokens": self.input_tokens,
            "known_output_tokens": self.output_tokens,
            "known_cost_usd": self.cost,
        }


def _finite_number(value: object) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _valid_questions(questions: object) -> bool:
    if not isinstance(questions, dict) or not 1 <= len(questions) <= 128:
        return False
    for key, question in questions.items():
        if not isinstance(key, str) or not key or len(key) > 100:
            return False
        if not isinstance(question, dict) or set(question) - {"type", "instructions", "criteria"}:
            return False
        if question.get("type") != "noul":
            return False
        instructions = question.get("instructions")
        if not isinstance(instructions, str) or not instructions.strip():
            return False
        if "criteria" in question:
            criteria = question["criteria"]
            if not isinstance(criteria, dict) or set(criteria) != {"true", "false"}:
                return False
            if any(not isinstance(value, str) or not value.strip() for value in criteria.values()):
                return False
    return True


def _validated_answers(payload: object, questions: dict) -> dict | None:
    if not isinstance(payload, dict) or not is_jev_model(payload.get("model")):
        return None
    answers = payload.get("answers")
    if not isinstance(answers, dict) or set(answers) != set(questions):
        return None
    for answer in answers.values():
        if not isinstance(answer, dict) or set(answer) != {"type", "noul"}:
            return None
        value = answer.get("noul")
        if answer.get("type") != "noul" or not _finite_number(value) or not 0 <= value <= 1:
            return None
    return answers


class OpenRouterJevClient:
    """Synchronous typed decisions, with at most one transient retry.

    An injected ``httpx.Client`` is owned by its caller. Otherwise each evaluation
    closes its own client, including on exceptions. Redirects are never followed.
    """

    def __init__(self, settings: Settings, *, client: httpx.Client | None = None):
        self._api_key = settings.jev_api_key
        self.model = settings.jev_model
        self.timeout = settings.jev_timeout_seconds
        self.max_state_chars = settings.jev_max_state_chars
        self._client = client

    def evaluate(self, state: dict, questions: dict) -> tuple[dict, dict]:
        # Do not place even invalid model configuration into report metadata.
        usage = _Usage(self.model if is_jev_model(self.model) else "invalid-jev-model")
        if not is_jev_model(self.model):
            raise JevError("JEV_MODEL_INVALID", usage.snapshot())
        if not self._api_key.get_secret_value().strip():
            raise JevError("JEV_API_KEY_MISSING", usage.snapshot())
        if not isinstance(state, dict) or not _valid_questions(questions):
            raise JevError("JEV_REQUEST_INVALID", usage.snapshot())
        try:
            state_json = json.dumps(state, ensure_ascii=False, allow_nan=False)
            payload = {"model": self.model, "state": state, "questions": questions}
            # Validate serializability before counting a provider request.
            json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise JevError("JEV_REQUEST_INVALID", usage.snapshot()) from None
        if len(state_json) > self.max_state_chars:
            raise JevError("JEV_STATE_TOO_LARGE", usage.snapshot())

        try:
            context = nullcontext(self._client) if self._client is not None else httpx.Client()
            with context as client:
                for attempt in range(2):
                    usage.requests += 1
                    try:
                        response = client.post(
                            JEV_ENDPOINT,
                            headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
                            json=payload,
                            timeout=self.timeout,
                            follow_redirects=False,
                        )
                    except httpx.RequestError:
                        usage.add(None)
                        if attempt == 0:
                            time.sleep(0.1)
                            continue
                        raise JevError("JEV_TRANSPORT_ERROR", usage.snapshot()) from None
                    try:
                        result = response.json()
                    except (ValueError, UnicodeDecodeError):
                        result = None
                    usage.add(result)
                    if response.status_code in _TRANSIENT_STATUSES and attempt == 0:
                        time.sleep(0.1)
                        continue
                    if response.status_code != 200:
                        code = {
                            401: "JEV_AUTH_ERROR", 403: "JEV_AUTH_ERROR",
                            402: "JEV_CREDITS_ERROR", 429: "JEV_RATE_LIMIT",
                            413: "JEV_STATE_TOO_LARGE",
                        }.get(response.status_code, "JEV_HTTP_ERROR")
                        raise JevError(code, usage.snapshot())
                    answers = _validated_answers(result, questions)
                    if answers is None:
                        raise JevError("JEV_RESPONSE_INVALID", usage.snapshot())
                    return answers, usage.snapshot()
        except JevError:
            raise
        except Exception:
            # Includes caller-provided transports: their exception text may contain
            # keys or payloads. An unaccounted request has unknown billing.
            if usage.requests:
                usage.input_known = usage.output_known = usage.cost_known = False
            raise JevError("JEV_TRANSPORT_ERROR", usage.snapshot()) from None
        raise JevError("JEV_TRANSPORT_ERROR", usage.snapshot())  # pragma: no cover
