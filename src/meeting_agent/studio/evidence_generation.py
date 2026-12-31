"""Ground multi-speaker summaries in a single turn per action, before validation."""

import re

from pydantic import Field

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import _hash
from meeting_agent.studio import intelligence as base
from meeting_agent.studio.exchange_prompt import applies
from meeting_agent.studio.gateway import AgentError

PROFILE = "speaker-evidence-1"
CARDS = """
按 question 在不同发言中选最有用的两条直接答复，每条只说一个人的一件事。先选 refs（只填一个发言ID，系统从它读取发言人），再填 actor（实际执行者，沿用原文称呼，未明确就填空字符串），action（一句包括主体、动作和必要限定的简短陈述），evidence（支持它的连续原文，逐字抄约15字）。不要把采访者的提问当回答，不把转述者当执行者，不推断因果，区分目的和已经发生的结果。
只输出 {"items":[{"refs":["t2"],"actor":"原文主体","action":"带主体的一句陈述","evidence":"逐字摘录"}]}。最多两条，证据不足可少选或输出 {"items":[]}。"""


class Card(StrictModel):
    refs: list[str] = Field(min_length=1, max_length=5)
    actor: str | None = Field(max_length=100)
    action: str = Field(min_length=1, max_length=320)
    evidence: str = Field(min_length=1, max_length=800)


def grams(value):
    s = re.sub(r"[\W_]+", "", value.lower())
    return {s[i : i + 2] for i in range(len(s) - 1)}


def sentences(text):
    # Don't splice at commas, semicolons, decimals or within a condition.
    for span in re.finditer(r"[^。！？!?\n]+[。！？!?]*[”’」』]*", text):
        sentence = span[0].strip()
        if (
            sentence
            and len(sentence) <= 320
            and not sentence.rstrip("”’」』").endswith(("?", "？"))
        ):
            yield sentence


def locate(card, source):
    """Use the actor as a tie breaker only. Never rebind a fact to a different turn."""
    evidence = card["evidence"].strip()
    action = card["action"].strip()
    actor = card["actor"] or ""
    clues = grams(evidence) | grams(action)
    candidates = []
    for line in sentences(source):
        words = grams(line)
        common = len(clues & words)
        exact = any(len(c) >= 4 and c in line for c in (evidence, action))
        if exact or (common >= 3 and common * 4 >= min(len(words), len(clues))):
            candidates.append(((exact, common, bool(actor and actor in line)), line))
    return max(candidates, key=lambda x: x[0], default=None)


def project(raw, turns, *, extract=True):
    if not isinstance(raw, dict) or set(raw) != {"items"}:
        raise AgentError("invalid_response")
    source = {ref: text for ref, _, text in turns}
    speakers = {ref: speaker for ref, speaker, _ in turns}
    cards = base._validated(raw["items"], Card, source, 8)
    candidates = []
    for card in cards:
        if extract:
            matches = [(found, ref) for ref in card["refs"] if (found := locate(card, source[ref]))]
            if not matches:
                continue
            (_, text), ref = max(matches, key=lambda entry: entry[0][0])
            item = {"refs": [ref], "text": text}
        else:
            item = {"refs": card["refs"], "text": card["action"]}
        if item not in candidates:
            candidates.append(item)
    return choose(candidates, speakers)


def choose(items, speakers):
    if len(items) <= 2:
        return {"items": items}
    first = speakers[items[0]["refs"][0]]
    second = next((r for r in items[1:] if speakers[r["refs"][0]] != first), items[1])
    return {"items": [items[0], second]}


def eligible(payload, plan):
    return (
        payload.tool == "ask"
        and not payload.condense
        and not payload.strict_evidence
        and not payload.balanced_evidence
        and applies(payload.question, len(plan.turns))
    )


def prepare(doc, payload, gateway, workspace, verifier=None):
    plan = base.prepare(doc, payload, gateway, workspace, verifier)
    if eligible(payload, plan):
        view = plan.preview
        view["generation"] = PROFILE
        view["preview_hash"] = _hash([view["preview_hash"], PROFILE, CARDS])
    return plan


class EvidenceGateway:
    def __init__(self, gateway):
        self.gateway = gateway
        self.provider = gateway.provider

    def complete(self, model, system, data, limit):
        if not system.startswith(base.POLICY + base.QUESTION):
            raise AgentError("invalid_tool_input")
        instruction = base.POLICY + CARDS + system[len(base.POLICY + base.QUESTION) :]
        raw, count = self.gateway.complete(model, instruction, data, limit)
        return project(raw, data["turns"]), count


def generate(gateway, doc, payload, plan, progress, verifier=None):
    if not eligible(payload, plan):
        return base.generate(gateway, doc, payload, plan, progress, verifier)
    if plan.preview.get("generation") != PROFILE:
        raise AgentError("invalid_tool_input")
    result = base.generate(EvidenceGateway(gateway), doc, payload, plan, progress, verifier)
    result["generation"] = PROFILE
    return result
