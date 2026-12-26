"""Protect meeting scope and distinguish a question from the following response."""

import re
import unicodedata
from datetime import date

from meeting_agent.studio.evidence import excerpt_for_question, terms
from meeting_agent.studio.sources import seconds

_DATE_SCOPE = re.compile(
    r"^\s*(?:请(?:问|查找|查|看)?|帮我查|根据|回看|在|关于|按|找|查|看|那次|\s){0,6}"
    r"(?P<year>20\d\d)(?:年|[-/.])(?P<month>\d{1,2})(?:月|(?=[-/.]))"
    r"(?:(?:[-/.])?(?P<day>\d{1,2})[日号]?)?(?:份|召开的|举行的|开的|那次|那场|这次|这场|的|\s){0,6}"
    r"(?:会议|例会|周会|晨会|发布会|评审会|复盘会|月会|季度会|汇报会|讨论会|碰头会|启动会|座谈会)"
)
_LITERAL = re.compile(
    r"原话|谁问|谁提问|提问者|什么问题|问题清单|提了哪些问题|逐字稿|原文里|哪句|谁提出|"
    r"\b(?:who asked|which questions?|exact words?|verbatim|original quote)\b",
    re.I,
)
_ASKER = re.compile(
    r"^(?:(?:是|刚才|之前|请问)?谁(?:提问|问|提出)(?:了|过)?(?:关于)?|who asked(?: about)?)\s*[：:“\x22]?",
    re.I,
)
_TRIM = re.compile(r"(?:谢谢(?:您|大家)?|多谢|thanks?|thank you)[。！.! ]*$", re.I)
_ENDS = re.compile(r"[?？](?:\s*(?:谢谢(?:您|大家)?|多谢|thanks?|thank you)[。！.! ]*)?$", re.I)
_REQUEST = re.compile(
    r"请问|想问|能否|可否|怎么看|请.{0,12}(?:介绍|说明|分析|解读|展望|解释)|如何看"
)
_PIVOT = re.compile(
    r"^(?:下一个问题|我们请下一位|有请|换个话题|会议到此|散会|这个问题先跳过|"
    r"next (?:topic|question|speaker)|let'?s move on|we(?:'re| are) out of time|#\w+)",
    re.I,
)
_SIGNAL = re.compile(
    r"^(?:(?:谢谢|感谢).{0,15}(?:提问|问题|关注)|回答|关于|你提到|您提到|"
    r"是的|不是|还没|不确定|目前无法|暂时|没有|可以|不能|同意|不同意|不知道|我不清楚|我来|我负责|负责人|我们将|已经|我会|"
    r"今天|明天|后天|[本下这]?周[一二三四五六日天]|[0-9]+|"
    r"(?:thank(?:s| you).{0,12}question|yes|no|sure|not yet|we will|i don't know|it is|the answer)\b)",
    re.I,
)
_ACK = re.compile(
    r"^(?:好的?|嗯+|谢谢(?:您|你的提问|您的提问)?|感谢(?:你|您)的提问|ok(?:ay)?|thank you|thanks|thanks for the question)[\s!。！.]*$",
    re.I,
)


def scope_mismatch(doc, question):
    """An explicit request for another meeting is not a question about event dates."""
    if not doc.get("meeting_date"):
        return None
    match = _DATE_SCOPE.match(unicodedata.normalize("NFKC", question))
    if not match:
        return None
    try:
        y, m, d = int(match["year"]), int(match["month"]), int(match["day"] or "1")
        wanted = date(y, m, d).isoformat()[: 10 if match["day"] else 7]
    except ValueError:
        return None
    actual = str(doc["meeting_date"])
    if not actual.startswith(wanted):
        return {"requested": wanted, "current": actual}
    return None


def within_period(doc, question):
    """After selecting a matching meeting, search for the topic, not its date prefix."""
    if not doc.get("meeting_date"):
        return question
    normalized = unicodedata.normalize("NFKC", question)
    m = _DATE_SCOPE.match(normalized)
    if not m or scope_mismatch(doc, question):
        return question
    try:
        date(int(m["year"]), int(m["month"]), int(m["day"] or "1"))
    except ValueError:
        return question
    rest = re.sub(r"^(?:上|中|里|的)?[，,：:\s]*", "", normalized[m.end() :])
    return rest if len(rest.strip()) >= 2 else question


def _key(text):
    return re.sub(
        r"[\W_]+", "", unicodedata.normalize("NFKC", _TRIM.sub("", text.strip())).casefold()
    )


def _close(a, b):
    if a.get("part") != b.get("part"):
        return False
    if a.get("start") is not None and b.get("start") is not None:
        return -10 <= b["start"] - (a.get("end") or a["start"]) <= 120
    if a.get("clock") and b.get("clock"):
        return 0 <= seconds(b["clock"]) - seconds(a["clock"]) <= 120
    return True


def _is_question(text):
    return (
        _ENDS.search(text)
        or (("？" in text or "?" in text) and _TRIM.search(text))
        or (_REQUEST.search(text) and not re.search(r"提问|我来回答", text[:25]))
    )


def _replies(turns, i, question):
    prompt = turns[i]
    words = set(terms(question))
    context = set(terms(prompt["text"]))
    speaker = None
    choices = []
    for j in range(i + 1, min(i + 6, len(turns))):
        reply = turns[j]
        body = reply["text"].strip()
        if not _close(turns[j - 1], reply) or not body or _PIVOT.search(body):
            break
        if speaker is not None and reply.get("speaker") != speaker:
            break
        if _ACK.fullmatch(body):
            continue
        speaker = reply.get("speaker")
        if not speaker or speaker == prompt.get("speaker"):
            break
        if _ENDS.search(body):
            if _SIGNAL.search(body) and "。" in body:
                continue
            break
        tokens = set(terms(body))
        related = tokens & words
        overlap = tokens & context
        direct = bool(_SIGNAL.search(body))
        if not direct and len(related) < min(2, max(1, len(words) // 4)) and len(overlap) < 3:
            continue
        if len(_key(body)) < 2:
            continue
        relevance = 2 * len(related) + min(5, len(overlap)) + int(direct)
        choices.append((relevance, j, reply))
    if not choices:
        return []
    # Show at most two excerpts per exchange, so a long reply does not
    # push another response from the same discussion off the screen.
    order = sorted(choices, key=lambda v: (-v[0], v[1]))[:2]
    return [
        {"text": excerpt_for_question(t, question), "refs": [t["id"]], "prompt_ref": prompt["id"]}
        for _, _, t in order
    ]


def exchange(turns, question):
    asker = _ASKER.match(question)
    if not asker and (
        _LITERAL.search(question)
        or not (
            _is_question(question)
            or re.search(
                r"[?？]|为什么|怎么|谁|何时|多少|几号|怎样|哪里|是否|能否|是什么", question
            )
        )
    ):
        return None
    key = _key(question[asker.end() :] if asker else question)
    if len(key) < (5 if re.search(r"[一-鿿]", key) else 7):
        return None
    prompts = []
    for i, t in enumerate(turns):
        line = t["text"]
        if len(line) < len(key) or not _is_question(line):
            continue
        if key in _key(line):
            prompts.append(i)
    if not prompts:
        return None
    if asker:
        items = [
            {
                "text": (turns[i].get("speaker") or "发言人未标注")
                + " · "
                + excerpt_for_question(turns[i], question),
                "refs": [turns[i]["id"]],
            }
            for i in prompts[-8:]
        ]
        return {
            "engine": "local",
            "intent": "prompt_source",
            "items": items,
            "total": len(prompts),
            "scanned_turns": len(turns),
            "insufficient": False,
            "retrieval": "exchange",
        }
    candidates = []
    for i in reversed(prompts[-4:]):
        candidates.extend(_replies(turns, i, question))
    return {
        "engine": "local",
        "intent": "dialogue",
        "items": candidates,
        "total": len(candidates),
        "scanned_turns": len(turns),
        "insufficient": not candidates,
        "retrieval": "exchange",
        "related": []
        if candidates
        else [
            {"text": excerpt_for_question(turns[i], question, 140), "refs": [turns[i]["id"]]}
            for i in prompts[-2:]
        ],
    }
