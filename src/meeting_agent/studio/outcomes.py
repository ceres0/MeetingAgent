"""Read written agenda records in order. Report their words, not a vote inferred from a heading."""

import re
import unicodedata

_NUM = r"(?:[0-9]{1,4}|[零〇一二两三四五六七八九十]{1,3})"
_TITLE = re.compile(
    rf"^(?:议题|議題|议案|Topic|Item)\s*#?\s*({_NUM})(?=[、.．:：，,）)\s\-]|$)[、.．:：，,）)\s\-]*(.*)$",
    re.I,
)
_ANY_TITLE = re.compile(r"^(?:议题|議題|议案|topic\b|item\s+[A-Z])", re.I)
_FIELD = re.compile(
    r"^(?P<label>(?:会议|评审|审议|討論|讨论)?(?:结论|結論|决议|決議|处理结果)|遗留(?:问题|事项)?|待跟进事项|待解决问题|outcome|conclusions?|resolutions?|open (?:issues|questions)|follow[\s-]?ups?)\s*(?:[：:]\s*(?P<value>.*)|$)",
    re.I,
)
_PENDING = re.compile(r"^(遗留|待|open |follow)", re.I)
_OTHER = re.compile(
    r"^(?:汇报人|报告人|记录人|负责人|议题负责人|联系人|参与者|参与人|会议信息|提案人|参考链接|会议链接|资料链接|相关资料|会议地点|汇报材料|主持人|报告材料|抄送|讨论过程|背景|reporter|presenter|attachments?|attendees|agenda|date|meeting time|owner|minutes|action items?)\s*(?:[:：]|$)",
    re.I,
)
_BARRIER = re.compile(
    r"^(?:\s*[-=*─]{4,}\s*$|#{1,4}\s+|(?:下次会议|参会名单|附件|补充材料|下一项|散会|end of meeting|next meeting|minutes of meeting)\s*(?:[:：]|$))",
    re.I,
)
_NUMBERED = re.compile(
    rf"(?:第\s*({_NUM})\s*(?:个|個|项|項)?\s*(?:议题|議題|议案)|(?:议题|議題|议案|topic|item)\s*(?:第|#)?\s*({_NUM}))(?![0-9一二三四五六七八九十])",
    re.I,
)
_QUESTION = re.compile(
    r"结论|結論|决议|决定|結果|结果|怎么定|同意|通过|批准|是否获批|暂缓|议题详情|outcome|decision|resolution|approved",
    re.I,
)
_REMAINS = re.compile(
    r"遗留|未决|待办|待解决|还要做什么|待跟进|跟进项|剩余问题|open (?:issues|questions)|follow[\s-]?up",
    re.I,
)
_END = re.compile(r"[\s。？?！!]+$")
_QUOTED = re.compile(r'^[「“《"‘](.+)[」”》"’](.*)$')
_SCALAR = "零一二三四五六七八九"


def ordinal(token):
    token = token.replace("两", "二").replace("〇", "零")
    if token.isdecimal():
        return int(token)
    if token in _SCALAR and len(token) == 1:
        return _SCALAR.index(token)
    left, middle, right = token.partition("十")
    if (
        middle
        and (not left or len(left) == 1 and left in _SCALAR)
        and (not right or len(right) == 1 and right in _SCALAR)
    ):
        return (10 if not left else _SCALAR.index(left) * 10) + (
            0 if not right else _SCALAR.index(right)
        )
    return None


def _plain(value):
    return re.sub(r"^(?:#{1,5}\s+|[-+]\s+)", "", value.strip()).replace("**", "").strip(" \t*_#")


def _source(turn):
    if turn.get("edited") or not turn.get("quote"):
        return turn["text"].strip()
    # A field such as "scope: ..." is occasionally mistaken for a speaker.
    return turn["quote"].strip()


def agenda(turns):
    sections = []
    current = None
    target = None
    for turn in turns:
        line = _source(turn)
        text = _plain(line)
        part = turn.get("part", 0)
        if current and current["part"] != part:
            current = target = None
        title = _TITLE.match(text)
        if title:
            number = ordinal(title[1])
            name = title[2].strip()
            current = target = None
            if name and number:
                current = {
                    "number": number,
                    "title": name,
                    "part": part,
                    "ref": turn["id"],
                    "labels": {},
                    "outcome": [],
                    "pending": [],
                }
                sections.append(current)
            continue
        if not current:
            continue
        if field := _FIELD.fullmatch(text):
            target = "pending" if _PENDING.search(field["label"]) else "outcome"
            current["labels"].setdefault(target, []).append(turn["id"])
            text = field["value"] or ""
        elif _BARRIER.match(line) or _ANY_TITLE.match(text) or _BARRIER.match(text):
            current = target = None
            continue
        elif _OTHER.match(text):
            target = None
        if target and text and any(c.isalnum() for c in text):
            current[target].append({"text": text, "refs": [turn["id"]]})
    return [s for s in sections if s["labels"]]


def _match(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold()).strip("。；;：:")


def _request(query):
    query = re.sub(
        r"^(?:(?:请问|帮我查一下|查一下|关于|请列出|请查|请看)\s*)+",
        "",
        _END.sub("", query.strip()),
    )
    quoted = _QUOTED.fullmatch(query)
    if quoted:
        title, suffix = quoted.groups()
        if not (_QUESTION.search(suffix) or _REMAINS.search(suffix)):
            return None
        return None, title, suffix
    ids = list(_NUMBERED.finditer(query))
    if not (_QUESTION.search(query) or _REMAINS.search(query)):
        return None
    if len(ids) > 1:
        return "multiple", None, query
    if ids:
        index = ids[0]
        return ordinal(index[1] or index[2]), None, query[: index.start()] + query[index.end() :]
    match = re.match(
        r"^(.{2,400}?)(?:的)?(?:会议)?(?:结论|结論|决议|决定|评审结果|遗留问题|待办|是否通过|通过了吗|是否获批|怎么定)(.{0,12})$",
        query,
    )
    if match:
        return None, match[1], query[len(match[1]) :]
    return None


def _base(count):
    return {
        "engine": "local",
        "retrieval": "agenda",
        "intent": "agenda",
        "items": [],
        "related": [],
        "total": 0,
        "insufficient": True,
        "scanned_turns": count,
    }


def _related(sections):
    return [{"text": f"议题{v['number']} · {v['title']}", "refs": [v["ref"]]} for v in sections[:5]]


def lookup(question, minutes):
    topics = minutes.get("agenda", [])
    if not topics:
        return None
    request = _request(question)
    if not request:
        return None
    number, title, suffix = request
    output = _base(minutes["scanned_turns"])
    if number == "multiple":
        return {**output, "agenda_gap": "multiple"}
    if title:
        q = _match(title)
        found = [row for row in topics if q and _match(row["title"]) == q]
        if not found:
            # Generic questions such as "今天的决定" still use the usual tool.
            if not _QUOTED.fullmatch(_END.sub("", question.strip())):
                return None
    else:
        found = [row for row in topics if row["number"] == number]
    if len(found) != 1:
        return {
            **output,
            "agenda_gap": "ambiguous" if found else "missing",
            "related": _related(found),
        }
    topic = found[0]
    fields = []
    if _QUESTION.search(suffix):
        fields.append("outcome")
    if _REMAINS.search(suffix):
        fields.append("pending")
    if not fields:
        return None
    output["agenda_topic"] = {
        "title": topic["title"],
        "ref": topic["ref"],
        "number": topic["number"],
    }
    output["agenda_missing"] = [f for f in fields if not topic[f]]
    for field in fields:
        for row in topic[field]:
            refs = list(dict.fromkeys([*row["refs"], topic["ref"], *topic["labels"][field]]))
            output["items"].append({"text": row["text"], "refs": refs[:4], "field": field})
    if not output["items"]:
        return {**output, "agenda_gap": "empty", "related": _related(found)}
    output["total"] = len(output["items"])
    output["items"] = output["items"][:12]
    output["insufficient"] = False
    return output
