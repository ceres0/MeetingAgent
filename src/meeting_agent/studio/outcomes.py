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
    rf"(?:第\s*({_NUM})\s*(?:个|個|项|項)?\s*(?:议题|議題|议案)|(?:议题|議題|议案|\btopic|\bitem|\bno\.?)\s*(?:第|#|编号)?\s*({_NUM}))(?![0-9一二三四五六七八九十])",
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


def complete_heading(text, folded):
    title = _TITLE.fullmatch(_plain(text))
    return bool(title and title[2].casefold() == folded)


def _source(turn):
    if turn.get("edited") or not turn.get("quote"):
        return turn["text"].strip()
    # A field such as "scope: ..." is occasionally mistaken for a speaker.
    return turn["quote"].strip()


def _cells(text):
    return [
        re.sub(r"<br\s*/?>", " ", col.strip().replace(r"\|", "|"), flags=re.I).replace("**", "")
        for col in re.split(r"(?<!\\)\|", text.strip().strip("|"))
    ]


def _columns(cells):
    result = {}
    aliases = {
        "number": r"议题编号|议题序号|序号|编号|(?:item|topic)\s*(?:id|no\.?)|no\.",
        "title": r"议题(?:名称|内容)?|标题|议程|topic|title",
        "outcome": r"会议结论|结论|决议|评审结果|decision|outcome",
        "pending": r"遗留问题|待跟进|open issues",
        "notes": r"会议纪要|纪要|讨论记录|记录|notes|minutes",
    }
    for i, label in enumerate(cells):
        for name, pattern in aliases.items():
            if re.fullmatch(pattern, label, re.I):
                if name in result:
                    return None
                result[name] = i
    if {"number", "title"} <= result.keys() and result.keys() & {"outcome", "pending", "notes"}:
        return result
    return None


def _table(current, cells, turn, more=()):
    columns, heading, part = current
    if max(columns.values()) >= len(cells) or part != turn.get("part", 0):
        return None
    m = re.fullmatch(rf"(?:no[.]?|#|议题)?\s*({_NUM})", cells[columns["number"]], re.I)
    if not m or not (n := ordinal(m[1])):
        return None
    name = cells[columns["title"]]
    if not name:
        return None
    item = {
        "number": n,
        "title": name,
        "part": part,
        "ref": turn["id"],
        "labels": {},
        "outcome": [],
        "pending": [],
        "notes": [],
    }
    for field in ("outcome", "pending", "notes"):
        if field not in columns:
            continue
        item["labels"][field] = [heading]
        value = cells[columns[field]]
        if value and any(c.isalnum() for c in value):
            item[field].append({"text": value, "refs": [turn["id"], *more]})
    return item


def agenda(turns):
    sections = []
    current = None
    target = None
    table = None
    until = 0
    for position, turn in enumerate(turns):
        if position < until:
            continue
        line = _source(turn)
        if line.startswith("|"):
            current = target = None
            more = []
            tail = turn
            while (
                not line.endswith("|") and position + len(more) + 1 < len(turns) and len(more) < 3
            ):
                following = turns[position + len(more) + 1]
                if (
                    tail.get("char_end") is None
                    or tail["char_end"] != following.get("char_start")
                    or tail.get("part") != following.get("part")
                ):
                    break
                line += _source(following)
                more.append(following["id"])
                tail = following
            until = position + len(more) + 1
            cells = _cells(line)
            if cols := _columns(cells):
                table = cols, turn["id"], turn.get("part", 0)
            elif table and (item := _table(table, cells, turn, more)):
                sections.append(item)
            continue
        table = None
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
                    "notes": [],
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
    result = []
    for s in sections:
        if not s["labels"]:
            continue
        # Label the presence of qualifying language. Never convert a heading,
        # reporter name, recommendation or majority of votes into approval.
        s["caveats"] = [v["refs"][0] for v in s["outcome"] if _CAVEAT.search(v["text"])]
        s["explicit_empty"] = len(s["pending"]) == 1 and bool(
            _NO_ISSUES.fullmatch(s["pending"][0]["text"])
        )
        result.append(s)
    return result


_NO_ISSUES = re.compile(
    r"(?:\d{1,2}[.、]\s*)?(?:无|暂无|没有|无遗留问题|无遗留|none|n/?a)[.。！!；;]?", re.I
)
_CAVEAT = re.compile(
    r"待(?:定|审|确认|后续|完善|处理|澄清|补充)|(?:不|未|没|暂不)(?:予|同意|通过|批准|考虑|建议)|原则上|有条件|前提(?=是|条件|为|下|之|[，。；:：,\s]|$)|需(?:要)?(?:先|再|补充|澄清|提供|整改|确认)|暂缓|推迟|延后|下次|再议|否决|驳回|暂时|通过后|完成后|\b(?:subject to|not (?:approved|agreed)|conditional|pending|defer(?:red)?|rejected)\b",
    re.I,
)


def highlights(topics):
    result = []
    for item in topics:
        rows = (
            item["outcome"] or item["notes"] or ([] if item["explicit_empty"] else item["pending"])
        )
        if not rows:
            continue
        values = [v for v in rows if not re.match(r"^(?:https?://|!\[)", v["text"], re.I)]
        if not values:
            continue
        first = values[0]
        refs = [*first["refs"], item["ref"]]
        body = first["text"]
        if item["outcome"]:
            # Retain a later caveat on the same topic, including its own reference.
            caveat = next((v for v in values[1:] if v["refs"][0] in item["caveats"]), None)
            if caveat and len(body) + len(caveat["text"]) < 440:
                body += " … " + caveat["text"]
                refs.extend(caveat["refs"])
        result.append(
            {
                "text": body[:440] + ("…" if len(body) > 440 else ""),
                "refs": list(dict.fromkeys(refs)),
                "agenda_number": item["number"],
            }
        )
        if len(result) == 3:
            break
    return result


def _match(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold()).strip(" 。；;：:")


_NOTES = re.compile(r"会议纪要|讨论记录|纪要里|记录了什么|写了什么|minutes|notes", re.I)
_SUBJECT = re.compile(r'[「“《"‘](.{1,500})[」”》"’]')
_TAIL_NUMBER = re.compile(
    rf"\s*(?:和|、|及|与|以及|,|，|and)\s*(?:第)?\s*({_NUM})(?![0-9一二三四五六七八九十])", re.I
)


def _targets(query):
    """Do not read identifiers or status words embedded in a quoted subject."""
    query = _END.sub("", query.strip())
    literal = _SUBJECT.search(query)
    title = None
    if literal:
        title = literal[1]
        remainder = query[: literal.start()] + query[literal.end() :]
    else:
        remainder = query
    ids = []
    for hit in _NUMBERED.finditer(remainder):
        ids.append(ordinal(hit[1] or hit[2]))
        pos = hit.end()
        while extra := _TAIL_NUMBER.match(remainder, pos):
            ids.append(ordinal(extra[1]))
            pos = extra.end()
    if not ids and not title:
        target = re.fullmatch(
            r"(?:请问|请查|关于|请列出)?(.{2,400}?)(?:的)?(?:会议)?(?:结论|結論|决议|决定|评审结果|遗留问题|待办|是否通过|通过了吗|是否获批|怎么定|会议纪要)(.{0,12})",
            query,
        )
        if target:
            title = target[1]
            remainder = query[target.end(1) :]
    fields = []
    if _QUESTION.search(remainder):
        fields.append("outcome")
    if _REMAINS.search(remainder):
        fields.append("pending")
    if not fields and _NOTES.search(remainder):
        fields = ["notes"]
    return list(dict.fromkeys(ids)), title, bool(literal), fields


def _choose(topics, number_list, title, explicit):
    if len(number_list) > 4 or (title and len(number_list) > 1):
        return [], "multiple", []
    matches = []
    if title is not None:
        q = _match(title)
        if not q:
            return [], "missing", []
        matches = [v for v in topics if _match(v["title"]) == q]
        if not matches and len(q) >= 4:
            # A phrase can be unique even when it is not the whole heading.
            # Versions and identifiers are indivisible.
            left = r"(?<![a-z0-9_.-])" if q[0].isascii() and q[0].isalnum() else ""
            right = r"(?![a-z0-9_.-])" if q[-1].isascii() and q[-1].isalnum() else ""
            pattern = re.compile(left + re.escape(q) + right)
            hits = [v for v in topics if q in _match(v["title"])]
            # A project name alone can denote its whole family. Never choose
            # a single sibling just because its suffix starts with punctuation.
            if not number_list and len(hits) > 1:
                return [], "ambiguous", hits
            matches = [v for v in hits if pattern.search(_match(v["title"]))]
        if not number_list:
            if not matches:
                return [], "missing" if explicit else None, []
            if len(matches) != 1:
                return [], "ambiguous", matches
            return matches, None, []
    result = []
    for n in number_list:
        options = [row for row in topics if row["number"] == n]
        if not options:
            return [], "missing", matches
        if title is not None:
            both = [v for v in options if v in matches]
            if not both:
                return [], "conflict", [options[0], *matches]
            options = both
        if len(options) > 1:
            return [], "ambiguous", options
        result.extend(options)
    return result, None, []


def _related(sections):
    return [
        {"text": f"文件 {v['part'] + 1} · 议题{v['number']} · {v['title']}", "refs": [v["ref"]]}
        for v in sections[:5]
    ]


def lookup(question, minutes):
    topics = minutes.get("agenda", [])
    if not topics:
        return None
    numbers, title, explicit, fields = _targets(question)
    if not fields or not (numbers or title):
        return None
    found, error, related = _choose(topics, numbers, title, explicit)
    output = {
        "engine": "local",
        "retrieval": "agenda",
        "intent": "agenda",
        "items": [],
        "related": [],
        "total": 0,
        "insufficient": True,
        "scanned_turns": minutes["scanned_turns"],
    }
    if error:
        return {**output, "agenda_gap": error, "related": _related(related)}
    if not found:
        return None
    output["agenda_topics"] = [{k: r[k] for k in ("title", "ref", "number", "part")} for r in found]
    output["agenda_missing"] = []
    lead, rest = [], []
    for topic in found:
        for field in fields:
            if not topic[field]:
                output["agenda_missing"].append({"number": topic["number"], "field": field})
                continue
            for index, row in enumerate(topic[field]):
                refs = list(dict.fromkeys([*row["refs"], topic["ref"], *topic["labels"][field]]))
                (lead if index == 0 else rest).append(
                    {
                        "text": row["text"],
                        "refs": refs[:6],
                        "field": field,
                        "agenda_number": topic["number"],
                    }
                )
    if not lead:
        possible = [*(_related(found)), *[r for v in found for r in v["notes"]][:3]]
        return {**output, "agenda_gap": "empty", "related": possible}
    output.update(total=len(lead) + len(rest), items=(lead + rest)[:12], insufficient=False)
    return output
