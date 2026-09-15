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
from meeting_agent.evidence_units import resolve_model_draft
from meeting_agent.prompts import (
    ANCHORED_REVIEW_PROMPT,
    DRAFT_PROMPT,
    EVIDENCE_DRAFT_PROMPT,
    ISSUE_REVIEW_PROMPT,
    PLAN_PROMPT,
    PROMPT_VERSION,
    RESPONSE_REVIEW_PROMPT,
    REVIEW_PROMPT,
    TRUNCATION_RECOVERY_PROMPT,
)
from meeting_agent.review_anchors import validate_review_anchors
from meeting_agent.schemas import (
    AnchoredCoverageReview,
    CoverageReview,
    Draft,
    ModelCoverageReview,
    ModelDraft,
    Plan,
)


class ModelPort(Protocol):
    def complete(self, stage: str, payload: dict) -> tuple[dict, dict]: ...


class ModelError(RuntimeError):
    def __init__(self, code: str, usage: dict):
        super().__init__(code)
        self.code = code
        usage["error_code"] = code
        self.usage = usage


class DeepSeekModel:
    uses_evidence_units = True
    review_contract = "anchored-issues-v2"
    review_all_replies = True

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
        unit_contract = stage == "draft" and "evidence_units" in payload
        anchor_contract = stage == "review" and payload.get("review_contract") == "anchored-issues-v2"
        issue_contract = stage == "review" and payload.get("review_contract") in {"issues-v1", "anchored-issues-v2"}
        schema = {"plan": Plan, "draft": ModelDraft if unit_contract else Draft,
                  "review": AnchoredCoverageReview if anchor_contract else ModelCoverageReview if issue_contract else CoverageReview}[stage]
        prompt = {"plan": PLAN_PROMPT, "draft": EVIDENCE_DRAFT_PROMPT if unit_contract else DRAFT_PROMPT,
                  "review": REVIEW_PROMPT}[stage]
        if stage == "review" and payload.get("response") is not None:
            prompt += "\n" + RESPONSE_REVIEW_PROMPT
        if issue_contract:
            prompt += "\n" + ISSUE_REVIEW_PROMPT
        if anchor_contract:
            prompt += "\n" + ANCHORED_REVIEW_PROMPT
        model_payload = dict(payload)
        if unit_contract:
            model_payload.pop("evidence", None)
            model_payload["evidence_units"] = [{"unit_id": unit["unit_id"], "quote": unit["quote"],
                                                "source_start": unit["char_start"]}
                                               for unit in payload["evidence_units"]]
        kind_lock = payload.get("required_response_kind") if unit_contract else None
        messages = [
            SystemMessage(content=prompt + "\nJSON schema:\n" + json.dumps(schema.model_json_schema(), ensure_ascii=False)),
            HumanMessage(content=json.dumps(model_payload, ensure_ascii=False)),
        ]
        started = time.monotonic()
        usage = {
            "provider": "deepseek", "model": self.settings.model, "prompt_version": PROMPT_VERSION,
            "stage": stage, "input_tokens": 0, "output_tokens": 0, "requests": 0,
            "schema_retries": 0, "transport_retries": 0, "unknown_usage": False,
            "finish_reasons": [], "truncation_retries": 0,
            "configured_thinking": self.settings.thinking,
            "effective_thinking": self.settings.thinking, "recovery_mode": "none",
            "schema_diagnostics": [],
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
                observed_kind = None
                raw = None
                if unit_contract:
                    raw = json.loads(response.content)
                    response_info = raw.get("response") if isinstance(raw, dict) else None
                    observed_kind = response_info.get("kind") if isinstance(response_info, dict) else None
                    if kind_lock is None and isinstance(observed_kind, str) and observed_kind in {"answer", "actions", "abstain", "clarify"}:
                        kind_lock = observed_kind
                    if kind_lock is not None and observed_kind != kind_lock:
                        raise ValueError("format repair cannot change the response kind")
                    parsed = ModelDraft.model_validate(raw).model_dump(mode="json")
                    selection = {group: [item["evidence_ids"] for item in parsed[group]]
                                 for group in ("answer", "actions")}
                    resolved = resolve_model_draft(parsed, payload["evidence_units"])
                    reply = resolved.pop("response")
                    resolved["insufficient_evidence"] = reply["kind"] == "abstain"
                    draft = Draft.model_validate(resolved).model_dump(mode="json")
                    return {**draft, "response": reply, "citation_selection": selection}, finish()
                data = schema.model_validate_json(response.content)
                if issue_contract:
                    for issue in data.issues:
                        for index, group in [(issue.claim_index, "answer"), (issue.action_index, "actions")]:
                            if index is not None and index >= len(payload.get("draft", {}).get(group, [])):
                                raise ValueError("review issue index is outside the reviewed draft")
                if anchor_contract:
                    validate_review_anchors(data.model_dump(mode="json"), payload)
                return data.model_dump(mode="json"), finish()
            except (ValidationError, TypeError, ValueError) as invalid:
                code = "schema_validation"
                if isinstance(invalid, json.JSONDecodeError):
                    code = "json_syntax"
                elif str(invalid) == "format repair cannot change the response kind":
                    code = "response_kind_changed"
                elif str(invalid).startswith("REVIEW_"):
                    code = "review_anchor_invalid"
                error_types = ([error["type"] for error in invalid.errors(include_input=False)]
                               if isinstance(invalid, ValidationError) else [])
                usage["schema_diagnostics"].append({
                    "error": code, "observed_kind": observed_kind if isinstance(observed_kind, str) and observed_kind in {"answer", "actions", "clarify", "abstain"} else None,
                    "locked_kind": kind_lock if isinstance(kind_lock, str) and kind_lock in {"answer", "actions", "clarify", "abstain"} else None,
                    "answer_items": len(raw["answer"]) if isinstance(raw, dict) and isinstance(raw.get("answer"), list) else None,
                    "action_items": len(raw["actions"]) if isinstance(raw, dict) and isinstance(raw.get("actions"), list) else None,
                    "error_types": [kind for kind in error_types if kind in {
                        "missing", "value_error", "literal_error", "extra_forbidden", "string_type", "list_type",
                        "dict_type", "too_short", "too_long", "model_type", "string_too_short", "string_too_long"}][:8],
                })
                if usage["schema_retries"] == 0:
                    usage["schema_retries"] += 1
                    instruction = "上一次响应未通过 JSON/schema 或证据选择校验。请重新生成完整 JSON，严格遵循字段类型、必填项、长度和示例；不要输出 Markdown。"
                    if unit_contract:
                        instruction += " 只选择本轮提供的unit_id，不要生成quote/citations。"
                        if kind_lock is not None:
                            instruction += f" 本次是格式修复，response.kind必须保持为{kind_lock}；修正与该类型不兼容的字段，不得翻转类型规避校验。"
                    if anchor_contract:
                        instruction += " 审核问题必须引用实际答复短句作为assertion_quote，需求锚点来自用户问题；证据里出现但答复没说的内容不能作为答复错误。"
                    messages.append(HumanMessage(content=instruction))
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
