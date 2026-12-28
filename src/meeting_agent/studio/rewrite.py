"""Optional single-turn local compression. No provider fallback, storage or task tool."""

import json
import re
import unicodedata
from threading import Lock

from pydantic import Field, model_validator

from meeting_agent.storage import _json
from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import CONDENSE, POLICY, QUESTION, answer_items
from meeting_agent.studio.local_planner import checked_model
from meeting_agent.studio.transcript import Versioned, check_version

ASK = "发言人表达的核心信息是什么？请改写成一句简短的中文纪要，尽量压缩，保留关键事实、条件和语气。"
MAX_CHARS = 600


class RewriteRequest(Versioned):
    ref: str = Field(pattern=r"^t[1-9][0-9]{0,5}$")
    strict_evidence: bool = Field(default=False, strict=True)
    balanced_evidence: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def only_one_review_mode(self):
        if self.strict_evidence and self.balanced_evidence:
            raise ValueError("select one evidence mode")
        return self


def messages(text):
    # Only the selected utterance enters the model. Even the real turn ID,
    # speaker field, time zone and title are not needed in this task.
    payload = {
        "meeting_date": None,
        "timezone": None,
        "question": ASK,
        "turns": [["t1", None, text]],
    }
    return [
        {"role": "system", "content": POLICY + QUESTION + CONDENSE},
        {"role": "user", "content": _json(payload)},
    ]


class LocalRewrite:
    def __init__(self, root, *, shared=None):
        if shared is not None:
            self.model, self.tokenizer, self.lock = shared.model, shared.tokenizer, shared.lock
        else:
            self.model, self.tokenizer = checked_model(root)
            self.lock = Lock()

    def complete(self, text):
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler

        if not self.lock.acquire(blocking=False):
            raise AgentError("rewrite_busy")
        try:
            tok = self.tokenizer
            prompt = tok.apply_chat_template(
                messages(text), tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
            if len(tok.encode(prompt, add_special_tokens=False)) > 1200:
                raise AgentError("rewrite_long")
            return generate(
                self.model,
                tok,
                prompt=prompt,
                max_tokens=190,
                sampler=make_sampler(temp=0),
                verbose=False,
            )
        finally:
            self.lock.release()


def normalized_size(text):
    return len(re.sub(r"\W+", "", unicodedata.normalize("NFKC", text).casefold()))


def rewrite(doc, payload, engine, verifier=None):
    check_version(doc, payload)
    if engine is None:
        raise AgentError("rewrite_unavailable")
    selected = next((t for t in doc["turns"] if t["id"] == payload.ref), None)
    if not selected:
        raise AgentError("invalid_citation")
    text = selected["text"]
    if len(text) > MAX_CHARS:
        raise AgentError("rewrite_long")
    if "<|" in text or not normalized_size(text):
        raise AgentError("rewrite_input")
    try:
        raw = engine.complete(text)
    except AgentError:
        raise
    except Exception:
        raise AgentError("rewrite_failed") from None
    base = {
        "ref": payload.ref,
        "content_revision": doc["content_revision"],
        "read_only": True,
        "strict_evidence": payload.strict_evidence,
        "balanced_evidence": payload.balanced_evidence,
        "source_size": normalized_size(text),
        "engine": "local_qwen",
        "scanned_turns": 1,
    }
    try:
        if not isinstance(raw, str) or len(raw) > 8000:
            raise ValueError("invalid output")
        values = answer_items(json.loads(raw), {"t1": {"id": "t1", "text": text}})
    except (ValueError, TypeError, RecursionError, AgentError) as exc:
        code = exc.code if isinstance(exc, AgentError) else "invalid_response"
        return {**base, "state": "source_only", "code": code}
    if len(values) != 1:
        return {**base, "state": "source_only", "code": "no_single_answer"}
    # Remap only after validating the citation in its isolated namespace.
    line = values[0]
    line["refs"] = [payload.ref]
    result = {"items": [line]}
    check_result(
        "ask",
        result,
        doc["turns"],
        verifier,
        strict_evidence=payload.strict_evidence,
        balanced_evidence=payload.balanced_evidence,
    )
    if not result["items"]:
        return {**base, **result, "state": "source_only", "code": "meaning"}
    size = normalized_size(line["text"])
    if size == 0 or size * 10 > 9 * base["source_size"]:
        return {**base, "state": "source_only", "code": "insufficient_reduction"}
    return {**base, **result, "state": "draft", "draft_size": size}
