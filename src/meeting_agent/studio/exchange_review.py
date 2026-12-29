"""Read-only review of one pasted sentence. Never publish it as a generated answer."""

from typing import Annotated

from pydantic import Field, field_validator

from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.exchange_check import nearby
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.transcript import Versioned, check_version
from meeting_agent.studio.turn_alignment import Alignment, surface

REF = Annotated[str, Field(pattern=r"^t[1-9][0-9]{0,6}$")]
ERRORS = {
    "unverified_number": "选中的发言没有直接支持全部数字或单位。",
    "unverified_quantity": "请核对数量和单位是否来自同一处发言。",
    "unverified_date": "选中的发言不能完整支持这处日期。",
    "unverified_relation": "同一数值可能被放到了不同的对象或期间。",
    "invalid_citation": "句子中标记的引文与勾选的发言不一致。",
}


class SentenceRequest(Versioned):
    text: str = Field(min_length=1, max_length=800, strict=True)
    refs: list[REF] = Field(min_length=1, max_length=5)
    strict_evidence: bool = Field(default=False, strict=True)

    @field_validator("text")
    @classmethod
    def enough_text(cls, value):
        if len(surface(value).text) < 2:
            raise ValueError("insufficient text")
        return value.strip()

    @field_validator("refs")
    @classmethod
    def distinct(cls, refs):
        if len(refs) != len(set(refs)):
            raise ValueError("duplicate citation")
        return refs


def review_sentence(doc, request):
    check_version(doc, request)
    turns = doc["turns"]
    positions = {v["id"]: i for i, v in enumerate(turns)}
    if any(k not in positions for k in request.refs):
        raise AgentError("invalid_citation")
    refs = sorted(request.refs, key=positions.get)
    items = [turns[positions[k]] for k in refs]
    if len({item.get("part") for item in items}) != 1:
        raise AgentError("different_meeting")
    if any(len(item["text"]) > 1000 for item in items):
        raise AgentError("review_turn_too_long")
    window = nearby(turns, positions, refs)
    output = {
        "content_revision": doc["content_revision"],
        "refs": refs,
        "read_only": True,
        "context_count": len(window) - len(refs),
        "strict_evidence": request.strict_evidence,
        "requests": 0,
        "review_evidence": [],
    }
    row = {"text": request.text, "refs": refs}
    try:
        check_values([row], {v["id"]: v for v in items})
    except AgentError as exc:
        return output | {
            "state": "check",
            "issue": exc.code,
            "reason": ERRORS.get(exc.code, "请逐一核对引文、时间和数字。"),
        }
    # A first-person source can be repeated with its explicit author.
    # Keep all other checks (including a later correction) on the actual quote.
    if len(items) == 1:
        speaker = items[0].get("speaker")
        source = items[0]["text"].strip()
        if (
            speaker
            and len(speaker) >= 2
            and source.startswith("我负责")
            and request.text.rstrip("。") == speaker + source[1:].rstrip("。")
        ):
            row = {"text": source, "refs": refs}
    result = {"items": [row]}
    check_result("ask", result, window, strict_evidence=request.strict_evidence)
    notes = result.get("withheld") or result.get("claim_advice")
    if notes:
        note = notes[0]
        output.update(
            state="check" if result.get("withheld") else "notice",
            issue=note["issue"],
            reason=note["reason"],
            detail=note.get("route", {}).get("detail"),
        )
        if note.get("review_evidence"):
            output["review_evidence"] = note["review_evidence"]
        elif len(note["refs"]) == 1 and note.get("source_span"):
            a, b = note["source_span"]
            output["review_evidence"] = [
                {"ref": refs[0], "start": a, "end": b, "cited": True, "kind": "anchor"}
            ]
        elif note["issue"] == "revision" and note["refs"][-1] not in refs:
            output["later_ref"] = note["refs"][-1]
        return output

    index = Alignment(window, refs)
    ranks = index.rank(request.text)
    hit = ranks.top(index.cited)
    if not hit or hit.weight < 1.0 or hit.covered < 2:
        return output | {
            "state": "uncertain",
            "reason": "选中原话与这句话的共同内容太少，请先核对出处。",
        }
    return output | {
        "state": "unconfirmed",
        "reason": "当前检查没有找到明确冲突。仍请对照发言人、条件和语气。",
        "review_evidence": [index.mark(hit, "anchor")],
    }
