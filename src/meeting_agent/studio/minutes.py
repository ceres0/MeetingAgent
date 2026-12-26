"""Offline agent tools: extract attributable statements, answer by excerpt, never execute.

Every presentation item points back to one or more turn IDs. Calendar calculations
are deliberately narrower than keyword detection and keep the original phrase.
"""

import re

from meeting_agent.retrieval import tokenize
from meeting_agent.semantic_dates import derive_due_date

DECISION = re.compile(
    r"最终决定|决定|敲定|定下来|结论[：:]|达成一致|一致同意|确认采用|确定采用|确认改为|就按.+执行|拍板|\b(?:decided|decision|agreed to|approved)\b",
    re.I,
)
OPEN = re.compile(
    r"没(?:有)?定|尚未|还未|还没|待定|有待|待确认|未确定|没讨论|未讨论|待讨论|待解决|待核实|没有结论|下次再|[?？]$|\b(?:TBD|unresolved|open question|not decided)\b",
    re.I,
)
RISK = re.compile(
    r"风险|隐患|阻塞|卡在|阻碍|瓶颈|可能延期|故障|超标|超时|缺口|依赖于|\b(?:risk|blocked|blocker|delayed|outage)\b",
    re.I,
)
TENTATIVE = re.compile(
    r"提议|建议|可以考虑|或许|不如|能不能|考虑让|暂时考虑|暂定|希望|要不|打算|计划让|看能否|\b(?:suggest|propose|might|could|maybe|tentative)\b",
    re.I,
)
NEGATIVE = re.compile(
    r"不再|暂不|不需要|不用|取消|撤销|放弃|作废|否决|别让|不做|不要|无需|已(?:经)?完成|上次.+负责|没有决定|未决定|\b(?:cancelled|canceled|no longer|not going to|did not|already done)\b",
    re.I,
)
CONDITION = re.compile(
    r"如果|只有|待.{1,32}(?:通过|确认|到位)后|前提是|必须先|等.{1,30}再|通过后|批准后|才能|才可|否则|\b(?:only if|if |unless|once |subject to)\b",
    re.I,
)
CHANGE = re.compile(
    r"更正|改由|改为|改到|调整为|替代|推迟到|延期至|纠正|此前.+作废|改成|取消|撤销|\b(?:instead|change(?:d)? to|correction|rescheduled)\b",
    re.I,
)
DATE = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)|(?:\d{4}年)?[0-9一二三四五六七八九十]{1,3}月[0-9一二三四五六七八九十]{1,3}[号日]|(?:下下|这|本|下)?周[一二三四五六日天]|今天|明天|后天|月底|下周末|本周末|下周内|\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow|today)\b",
    re.I,
)
AMBIGUOUS = re.compile(
    r"大概|大约|左右|可能|争取|预计|尽量|暂定|待定|不一定|尚未|不早于|不晚于.+或|非(?:常)?确定|不确定"
)
NAME = r"[\u3400-\u9fff·]{2,4}?|[A-Za-z][\w.-]{0,38}?"
ACTION = re.compile(
    rf"(?:^|[，,。；;！!：:\s])(?:那|好[的啊]?，?|这部分|这件事|接下来|确认)?"
    rf"(?:(?:{DATE.pattern})前?)?(?:改由|交给|由|请)?(?P<name>我|{NAME})"
    rf"(?:将会|将负责|会负责|会在|负责|来负责|(?<!未)(?<!原)来|会(?=把|发|写|提交|整理|跟进|处理|更新|同步|完成|补|安排|确认|在|联系|准备|做|给|把|跟|明天|下周|本周|这周|周)|"
    rf"(?=\s*(?:今天|明天|后天|(?:这|本|下)?周[一二三四五六日天]).{{0,6}}(?:完成|提交|更新|交付|发送|发给|整理|核对|确认)))"
    rf"\s*(?P<task>.+)"
)
ENGLISH_ACTION = re.compile(
    r"^(?P<name>I|[A-Z][a-zA-Z-]{1,35})\s*(?:will |'ll |’ll |is responsible for )(?P<task>.+)"
)
PASSIVE = re.compile(
    rf"(?:^|[,，。;；])(?P<task>[^，,。！；;]{{2,80}}?)(?:改由|交给|由)(?P<name>我|{NAME})负责(?=[，,。；;]|$)"
)
EXPLICIT = re.compile(
    r"(?:^|[：:，,;；\s])(?:行动项?|待办(?:事项)?|任务|TODO|Action(?: item)?)\s*[：:]\s*([^；;。]+)",
    re.I,
)
ASSIGNEE = re.compile(
    r"(?:负责人|执行人|owner|assignee)\s*[：:为是]\s*([^。；;，,、\s]{1,80})", re.I
)
UNASSIGNED = {
    "待定",
    "未定",
    "未指定",
    "未知",
    "待确认",
    "TBD",
    "待分配",
    "某人",
    "大家",
    "我们",
    "团队",
    "谁",
    "需要",
    "还没",
    "没有",
    "后续",
    "可以",
    "谁来",
    "负责",
}
KINDS = ("decisions", "actions", "risks", "questions", "proposals", "changes")


def sentences(text: str):
    return [
        m.group().strip()
        for m in re.finditer(r".+?(?:[。！？!?]+|(?<!\d)\.(?=\s|$)|\n|$)", text)
        if m.group().strip()
    ]


def date_fields(text, doc):
    tokens = DATE.findall(text)
    raw = " / ".join(tokens)[:100] or None
    due = derive_due_date(raw, doc["meeting_date"], doc["meeting_timezone"])
    if len(tokens) != 1 or AMBIGUOUS.search(text):
        due["due_date"] = None
    if (
        due["due_date"]
        and doc["meeting_date"]
        and due["due_date"] < doc["meeting_date"]
        and not re.match(r"\d{4}", raw)
    ):
        due["due_date"] = None
    return {"due_raw": raw, "due_date": due["due_date"]}


def action_for(text, turn, doc):
    if TENTATIVE.search(text) or NEGATIVE.search(text) or text.endswith(("?", "？")):
        return None
    explicit = EXPLICIT.search(text)
    assigned = ASSIGNEE.search(text)
    personal = PASSIVE.search(text) or ACTION.search(text) or ENGLISH_ACTION.search(text)
    if explicit:
        title = re.split(r"[,，]\s*(?:负责人|截止|owner|due)", explicit[1], flags=re.I)[0]
        owner = assigned[1] if assigned else None
    elif personal:
        owner = personal["name"]
        title = personal["task"]
        if owner not in {"我", "I"} and (
            owner.startswith(
                (
                    "谁",
                    "这",
                    "上次",
                    "不",
                    "没有",
                    "还没",
                    "如何",
                    "将",
                    "要",
                    "请问",
                    "希望",
                    "需要",
                )
            )
            or owner.endswith(("人", "后", "先", "该", "然", "再", "前", "也", "还", "都"))
            or owner in UNASSIGNED
            or DATE.search(owner)
        ):
            return None
    else:
        return None
    if owner in {"我", "I"}:
        owner = turn.get("speaker")
    if owner in UNASSIGNED or (
        owner and re.fullmatch(r"(?:speaker|说话人|发言人)[ _-]*\d+", owner, re.I)
    ):
        owner = None
    title = re.sub(
        rf"^(?:最晚|在|于)?(?:{DATE.pattern})(?:之前|前|上午|下午|晚上)?[，, ]*",
        "",
        title,
        flags=re.I,
    )
    title = re.split(
        r"[,，;；]\s*(?:(?:最晚|最迟|截止|于|预计|争取|在|明天|后天|今天|[本下这]?周|[0-9])|前提是|如果|负责人)|\s+by\s+",
        title,
        flags=re.I,
    )[0]
    title = title.strip("。 .；;：:!！")
    if len(title) < 2 or title.startswith(("说", "参加", "讨论一下", "到", "了", "看一下情况")):
        return None
    condition = text if CONDITION.search(text) else None
    return {
        "text": title[:200],
        "refs": [turn["id"]],
        "owner": owner,
        "condition": condition,
        **date_fields(text, doc),
    }


def excerpt(text, limit=180):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def local_minutes(doc):
    groups = {key: [] for key in KINDS}
    topics, seen, superseded = [], set(), set()
    for turn in doc["turns"]:
        for text in sentences(turn["text"]):
            entry = {"text": excerpt(text, 500), "refs": [turn["id"]]}
            suggestion = TENTATIVE.search(text)
            undecided = OPEN.search(text)
            negative = NEGATIVE.search(text)
            change = CHANGE.search(text)
            if change and not (suggestion or undecided):
                groups["changes"].append(entry)
            if RISK.search(text):
                groups["risks"].append(entry)
            if undecided:
                groups["questions"].append(entry)
            if suggestion:
                groups["proposals"].append(entry)
            if (
                DECISION.search(text)
                and not (suggestion or undecided or CONDITION.search(text))
                and (not negative or change)
            ):
                groups["decisions"].append(entry)
            if change and not (suggestion or undecided):
                for previous in groups["actions"][-100:]:
                    if previous["text"] in text and previous["refs"][0] != turn["id"]:
                        superseded.add(previous["refs"][0])
            action = action_for(text, turn, doc)
            if action and (action["text"], action["owner"], action["due_raw"]) not in seen:
                seen.add((action["text"], action["owner"], action["due_raw"]))
                groups["actions"].append(action)
            if len(text) >= 8 and not (suggestion or undecided or action or negative):
                topics.append(entry)
    groups["actions"] = [a for a in groups["actions"] if a["refs"][0] not in superseded]
    # Avoid presenting an explicitly cancelled commitment as still active.
    summary = groups["decisions"][:2] or topics[:2] or groups["questions"][:1]
    if not summary and doc["turns"]:
        first = doc["turns"][0]
        summary = [{"text": excerpt(first["text"]), "refs": [first["id"]]}]
    return {
        "engine": "local",
        "summary": summary,
        **groups,
        "scanned_turns": len(doc["turns"]),
        "content_revision": doc["content_revision"],
    }


_INTENTS = (
    ("changes", re.compile(r"改动|调整|更正|变化|变更|取消|改了|changed|cancel", re.I)),
    ("risks", re.compile(r"风险|阻塞|隐患|卡住|卡点|问题点|risk|block", re.I)),
    (
        "questions",
        re.compile(
            r"待定|遗留|待确认|没定|未决|待解决|还没|开放问题|unresolved|open questions", re.I
        ),
    ),
    (
        "actions",
        re.compile(
            r"谁|负责|待办|任务|行动|跟进|截止|哪天|什么时候|分工|交付|下一步|需要做|要做|who|due|tasks?|actions?|deadline",
            re.I,
        ),
    ),
    ("decisions", re.compile(r"决定|决策|确定|结论|最终|定了|decision|decided", re.I)),
    ("proposals", re.compile(r"建议|提议|提案|suggest", re.I)),
    ("summary", re.compile(r"概括|总结|纪要|摘要|要点|讲了什么|重点|summary|summarize", re.I)),
)
_FILLER = re.compile(
    r"请问|能否|可以|帮我|帮忙|列一下|列出|关于|是什么|什么|哪些|有啥|这次|这场|本次|本场|这个|那个|会议|目前|还有|有哪些|有什么|相关|一下|总结一下|情况|是否|怎么|为什么|怎么样|的|了|吗|呢|是|有|在|做|要|由|让|来|和|跟|请|把|找|看|说|给|[?？。，！、；：:]"
)


def rank(question, turns, limit=6):
    """Bounded lexical retrieval. Generic intent cannot substitute for a missing topic."""
    terms = set(tokenize(question))
    if not terms:
        return []
    scored = []
    for t in turns:
        text = f"{t['speaker'] or ''} {t['text']}"
        hits = terms & set(tokenize(text))
        direct = question.casefold().strip() in text.casefold()
        score = len(hits) / len(terms) + (1 if direct else 0)
        if score >= 0.26 and (hits or direct):
            scored.append((score, t))
    return [t for _, t in sorted(scored, key=lambda pair: -pair[0])[:limit]]


def answer(doc, question, minutes):
    question = question.strip()
    intent = next((kind for kind, regex in _INTENTS if regex.search(question)), None)
    residual = question
    for _, regex in _INTENTS:
        residual = regex.sub(" ", residual)
    residual = _FILLER.sub(" ", residual)
    residual = " ".join(
        t
        for t in residual.split()
        if len(t) > 1
        and t.lower()
        not in {
            "what",
            "does",
            "are",
            "the",
            "when",
            "for",
            "is",
            "was",
            "and",
            "any",
            "will",
            "items",
            "to",
            "do",
        }
    )
    relevant = rank(residual, doc["turns"], 16) if residual else []
    # A drafting deadline and a release date can share the same noun. Require
    # the event words too, and surface later explicit corrections first.
    if relevant and re.search(r"哪天|什么时候|日期|几号|何时|截止|\bwhen\b", question, re.I):
        topics = [word for word in residual.split() if len(word) > 1]
        dated = [
            t
            for t in relevant
            if DATE.search(t["text"])
            and all(
                word.casefold() in (str(t["speaker"] or "") + t["text"]).casefold()
                for word in topics
            )
        ]
        if dated:
            changes = [t for t in dated if CHANGE.search(t["text"])]
            relevant = changes[::-1] or dated
            intent = "changes" if changes else intent
    ids = {item["id"] for item in relevant}
    items = []
    if intent:
        for item in minutes[intent]:
            if residual and not ids.intersection(item["refs"]):
                continue
            if intent == "actions":
                date = item["due_date"] or item["due_raw"] or "日期未定"
                title = f"{item['owner'] or '负责人待定'} · {item['text']} · {date}"
                if item.get("condition"):
                    title += "（有前置条件）"
                items.append({"text": title, "refs": item["refs"]})
            else:
                items.append(item)
    if not items and (residual or not intent):
        items = [
            {"text": excerpt(t["text"], 320), "refs": [t["id"]]}
            for t in (relevant if residual else rank(question, doc["turns"]))
        ]
        intent = "excerpts"
    return {
        "engine": "local",
        "intent": intent,
        "items": items[:8],
        "total": len(items),
        "insufficient": not items,
        "scanned_turns": len(doc["turns"]),
    }
