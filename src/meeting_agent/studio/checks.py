"""Pre-publication checks for a user-supplied draft.

The editor retains the complete original text and contiguous character ranges.
A low-overlap result is a request for evidence, never a proof of absence.
"""

import re

from meeting_agent.retrieval import tokenize
from meeting_agent.studio.minutes import (
    CHANGE,
    CONDITION,
    DATE,
    DECISION,
    NEGATIVE,
    OPEN,
    TENTATIVE,
    action_for,
    excerpt,
    rank,
)

LABELS = {
    "aligned": "找到相符原句",
    "tentative": "提议或未决",
    "condition": "遗漏条件",
    "changed": "后文有调整",
    "conflict": "字段不一致",
    "unsupported": "依据不足",
    "review": "需核对语义",
}

REASONS = {
    "aligned": "找到了相同表述，仍建议结合上下文确认。",
    "tentative": "原话保留了提议或未决语气，请勿直接写成承诺。",
    "condition": "原话含有执行前提，当前表述没有保留。",
    "changed": "检索到相关的更正或取消，请核对最新口径。",
    "conflict": "相关原话中的负责人或日期与草稿不一致。",
    "unsupported": "未找到足够相关的原话，保留为待确认。",
    "review": "找到了相近表述，未能自动核实全部细节。",
}


def draft_lines(text: str):
    lines = []
    for match in re.finditer(r"[^\r\n]+", text):
        line = match.group().strip()
        if not line or re.match(r"^#{1,6}\s", line):
            continue
        prefix = re.match(r"^(?:-\s*\[[ xX]\]\s+|[-*•] |[0-9]+[.、]\s*)", line)
        body = line[prefix.end() :].strip() if prefix else line
        if not body:
            continue
        start = match.start() + match.group().find(body)
        lines.append(
            {"id": f"c{len(lines) + 1}", "start": start, "end": start + len(body), "text": body}
        )
    if not lines or len(lines) > 60 or any(len(line["text"]) > 800 for line in lines):
        raise ValueError("one claim per line, up to 60 lines of 800 characters")
    return lines


def _check(line, doc):
    text = line["text"]
    comparable = re.sub(r"^(?:决定|结论|待办|行动|事项|决策|议题|风险|任务)[:：]\s*", "", text)
    candidates = rank(comparable, doc["turns"], 6)
    kind, suggestion = "unsupported", ""
    if candidates:
        closest = candidates[0]
        topic = set(tokenize(DATE.sub("", comparable))) - {"负责", "决定", "提交", "完成", "确认"}
        later = [
            t
            for t in doc["turns"]
            if t["char_start"] > closest["char_start"]
            and CHANGE.search(t["text"])
            and len(topic & set(tokenize(t["text"]))) >= min(2, max(1, len(topic)))
        ]
        source = closest["text"]
        evidence = [closest]
        claimed = action_for(comparable, {"id": "draft", "speaker": None}, doc)
        actual = action_for(source, closest, doc)
        if later:
            kind = "changed"
            evidence.append(later[-1])
        elif (OPEN.search(source) or TENTATIVE.search(source)) and not (
            OPEN.search(text)
            or TENTATIVE.search(text)
            or (DECISION.search(source) and not NEGATIVE.search(source))
        ):
            kind = "tentative"
        elif CONDITION.search(source) and not CONDITION.search(comparable):
            kind = "condition"
        elif comparable.strip("。.!！") == source.strip("。.!！"):
            kind = "aligned"
        elif (NEGATIVE.search(source) or CHANGE.search(source)) and not CHANGE.search(text):
            kind = "changed"
        elif (
            claimed
            and actual
            and claimed["owner"]
            and actual["owner"]
            and claimed["owner"] != actual["owner"]
        ) or (
            DATE.search(comparable)
            and DATE.search(source)
            and not set(DATE.findall(comparable)).intersection(DATE.findall(source))
            and not (
                claimed
                and actual
                and actual["due_date"]
                and claimed["due_date"] == actual["due_date"]
            )
        ):
            kind = "conflict"
        else:
            kind = "review"
        if kind not in {"aligned", "review"}:
            suggestion = excerpt(evidence[-1]["text"], 500)
        candidates = evidence
    return {
        **line,
        "kind": kind,
        "reason": REASONS[kind],
        "suggestion": suggestion,
        "refs": [t["id"] for t in candidates],
    }


def check_draft(text, doc):
    return {
        "engine": "local",
        "lines": [_check(line, doc) for line in draft_lines(text)],
        "scanned_turns": len(doc["turns"]),
        "total_turns": len(doc["turns"]),
    }
