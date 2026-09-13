"""LangChain model adapter and explicitly non-LLM offline fixture model."""

import json
import re
import time
from typing import Protocol

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    ContentFilterFinishReasonError,
    LengthFinishReasonError,
)
from pydantic import ValidationError

from meeting_agent.config import Settings
from meeting_agent.prompts import (
    DRAFT_PROMPT,
    PLAN_PROMPT,
    PROMPT_VERSION,
    REVIEW_PROMPT,
    TRUNCATION_RECOVERY_PROMPT,
)
from meeting_agent.schemas import CoverageReview, Draft, Plan


class ModelPort(Protocol):
    def complete(self, stage: str, payload: dict) -> tuple[dict, dict]: ...


class ModelError(RuntimeError):
    def __init__(self, code: str, usage: dict):
        super().__init__(code)
        self.code = code
        usage["error_code"] = code
        self.usage = usage


class DeepSeekModel:
    def __init__(self, settings: Settings, *, client=None):
        if client is None and not settings.api_key.get_secret_value():
            raise ValueError("DEEPSEEK_API_KEY is required for the deepseek provider")
        self.settings = settings
        self.client = client or ChatOpenAI(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=settings.model,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # One owner for retry policy; no multiplicative SDK retries.
            # Current ChatOpenAI translates its max_tokens argument into OpenAI's
            # max_completion_tokens. DeepSeek documents max_tokens instead, so
            # send it in extra_body where the SDK preserves the provider wire key.
            use_responses_api=False,
            extra_body={"thinking": {"type": settings.thinking},
                        "max_tokens": settings.max_output_tokens},
            **({"reasoning_effort": settings.reasoning_effort} if settings.thinking == "enabled" else {}),
        ).bind(response_format={"type": "json_object"})

    def complete(self, stage: str, payload: dict) -> tuple[dict, dict]:
        if stage not in {"plan", "draft", "review"}:
            raise ValueError("unknown model stage")
        schema = {"plan": Plan, "draft": Draft, "review": CoverageReview}[stage]
        prompt = {"plan": PLAN_PROMPT, "draft": DRAFT_PROMPT, "review": REVIEW_PROMPT}[stage]
        messages = [
            SystemMessage(content=prompt + "\nJSON schema:\n" + json.dumps(schema.model_json_schema(), ensure_ascii=False)),
            HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
        ]
        started = time.monotonic()
        usage = {
            "provider": "deepseek", "model": self.settings.model, "prompt_version": PROMPT_VERSION,
            "stage": stage, "input_tokens": 0, "output_tokens": 0, "requests": 0,
            "schema_retries": 0, "transport_retries": 0, "unknown_usage": False,
            "finish_reasons": [], "truncation_retries": 0,
            "configured_thinking": self.settings.thinking,
            "effective_thinking": self.settings.thinking, "recovery_mode": "none",
        }
        client = self.client

        def finish():
            usage["latency_ms"] = round((time.monotonic() - started) * 1000, 2)
            return usage

        def recover_truncation():
            nonlocal client
            if stage not in {"draft", "review"} or usage["truncation_retries"]:
                raise ModelError("MODEL_OUTPUT_TRUNCATED", finish()) from None
            usage["truncation_retries"] = 1
            usage["effective_thinking"] = "disabled"
            usage["recovery_mode"] = "non_thinking_compact"
            client = self._non_thinking_client()
            # Keep every original evidence character. Never echo a truncated
            # answer back into the prompt or enlarge the configured token budget.
            messages[0] = SystemMessage(content=messages[0].content + "\n" + TRUNCATION_RECOVERY_PROMPT)

        # There is one global schema retry and (draft/review only) one global
        # truncation recovery. Each logical call has <=2 transport attempts:
        # plan <=4 requests; draft/review <=6, without SDK-owned retries.
        while True:
            response = None
            truncated = False
            for transport_attempt in range(2):
                usage["requests"] += 1
                try:
                    response = client.invoke(messages)
                    break
                except LengthFinishReasonError as exc:
                    # The SDK parse endpoint may raise before returning an AIMessage.
                    # Its completion still has billable usage. Do not lose it or
                    # retry a known exhausted output budget as a network problem.
                    observed = exc.completion.usage
                    if observed:
                        usage["input_tokens"] += observed.prompt_tokens
                        usage["output_tokens"] += observed.completion_tokens
                    else:
                        usage["unknown_usage"] = True
                    usage["finish_reasons"].append("length")
                    truncated = True
                    break
                except ContentFilterFinishReasonError:
                    usage["unknown_usage"] = True
                    raise ModelError("MODEL_OUTPUT_FILTERED", finish()) from None
                except (APIConnectionError, APITimeoutError, APIStatusError) as exc:
                    usage["unknown_usage"] = True
                    transient = not isinstance(exc, APIStatusError) or exc.status_code in {408, 409, 429} or exc.status_code >= 500
                    if transient and transport_attempt == 0:
                        usage["transport_retries"] += 1
                        time.sleep(0.25)
                        continue
                    raise ModelError("PROVIDER_TRANSIENT_ERROR" if transient else "PROVIDER_REQUEST_REJECTED", finish()) from None
                except Exception:
                    usage["unknown_usage"] = True
                    raise ModelError("PROVIDER_CLIENT_ERROR", finish()) from None
            if truncated:
                recover_truncation()
                continue
            metadata = getattr(response, "usage_metadata", None)
            if metadata:
                usage["input_tokens"] += int(metadata.get("input_tokens", 0))
                usage["output_tokens"] += int(metadata.get("output_tokens", 0))
            else:
                usage["unknown_usage"] = True
            finish_reason = getattr(response, "response_metadata", {}).get("finish_reason")
            if isinstance(finish_reason, str):
                usage["finish_reasons"].append(finish_reason)
            if finish_reason == "length":
                recover_truncation()
                continue
            try:
                # Do not retain reasoning_content, raw prompts or raw malformed responses in telemetry.
                data = schema.model_validate_json(response.content)
                return data.model_dump(mode="json"), finish()
            except (ValidationError, TypeError, ValueError):
                if usage["schema_retries"] == 0:
                    usage["schema_retries"] += 1
                    messages.append(HumanMessage(content="上一次响应未通过 JSON/schema 校验。请重新生成完整 JSON，严格遵循字段类型、必填项、长度和示例；不要输出 Markdown。"))
                    continue
                raise ModelError("MODEL_SCHEMA_INVALID", finish()) from None

    def _non_thinking_client(self):
        """Retain transport/model settings, but omit reasoning_effort on the wire.

        model_copy preserves the configured HTTP client (including mock transport
        in tests). Passing reasoning_effort=None as an invoke override could send
        a null field; removing the model default instead lets the SDK omit it.
        Injected minimal test clients need only support invoke and model a response.
        """
        bound = getattr(self.client, "bound", None)
        if isinstance(bound, ChatOpenAI):
            recovery = bound.model_copy(update={
                "reasoning_effort": None,
                "extra_body": {**(bound.extra_body or {}), "thinking": {"type": "disabled"},
                               "max_tokens": self.settings.max_output_tokens},
            })
            kwargs = {key: value for key, value in self.client.kwargs.items()
                      if key != "reasoning_effort"}
            return recovery.bind(**kwargs)
        if isinstance(self.client, ChatOpenAI):
            return self.client.model_copy(update={
                "reasoning_effort": None,
                "extra_body": {**(self.client.extra_body or {}), "thinking": {"type": "disabled"},
                               "max_tokens": self.settings.max_output_tokens},
            })
        return self.client


class FakeModel:
    """Deterministic offline plumbing demo; never a measurement of LLM quality.

    Recognizes the explicit '行动：…；负责人：…；截止：…' fixture format only.
    General QA returns excerpts, and cannot perform semantic inference.
    """

    def complete(self, stage: str, payload: dict) -> tuple[dict, dict]:
        usage = {"provider": "fake", "model": "deterministic-fixture-v1", "stage": stage,
                 "input_tokens": 0, "output_tokens": 0, "latency_ms": 0, "requests": 0,
                 "schema_retries": 0, "transport_retries": 0, "unknown_usage": False,
                 "truncation_retries": 0, "recovery_mode": "none", "finish_reasons": [],
                 "prompt_version": PROMPT_VERSION}
        if stage == "plan":
            queries = [payload["question"][:300]]
            if payload.get("mode") == "actions":
                queries.append("行动 负责人 截止")
            return Plan(queries=queries, rationale="离线规则演示：按问题关键词检索原文").model_dump(), usage
        if stage == "review":
            return CoverageReview(assessment="complete", missing_aspects=[],
                                  rationale="离线固定审核只验证链路，不衡量回答覆盖率或真实模型理解质量。").model_dump(), usage
        if stage != "draft":
            raise ValueError("unknown model stage")
        evidence = payload.get("evidence", [])
        answer, actions = [], []
        for chunk in evidence:
            text = chunk["text"]
            quote = text[:800]
            if len(quote.strip()) < 4:
                continue
            cite = {"chunk_id": chunk["chunk_id"], "quote": quote}
            if len(answer) < 3:
                answer.append({"text": quote, "citations": [cite]})
            if payload.get("mode") == "actions":
                for match in re.finditer(r"行动[：:]([^；\n]+)；负责人[：:]([^；\n]+)；截止[：:]([^。；\n]+)", quote):
                    actions.append({"title": match[1].strip(), "owner": match[2].strip(),
                                    "due_date": match[3].strip(), "citations": [cite]})
        return Draft(answer=answer, actions=actions,
                     uncertainties=["离线规则模型只用于验证链路，不代表真实模型理解质量。"],
                     insufficient_evidence=not answer).model_dump(mode="json"), usage


def make_model(settings: Settings) -> ModelPort:
    return FakeModel() if settings.provider == "fake" else DeepSeekModel(settings)
