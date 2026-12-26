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
    r"原[话話]|[谁誰][问問]|[谁誰]提[问問]|提[问問]者|(?:提了?|[问問]了?)(?:什么|甚麼)[问問][题題]|"
    r"[问問][题題]清[单單]|提了哪些[问問][题題]|逐字稿|原文[里裡]|哪句|[谁誰]提出|"
    r"\b(?:who asked|which questions?|exact words?|verbatim|original quote)\b",
    re.I,
)
_ASKER = re.compile(
    r"^(?:(?:是|[刚剛]才|之前|[请請][问問])?[谁誰](?:提[问問]|[问問]|提出)(?:了|[过過])?(?:[关關][于於])?|who asked(?: about)?)\s*[：:“\x22]?",
    re.I,
)
_THANKS = r"(?:[谢謝]{2}(?:您|你|大家|特首|[局處处司部]長|[局处司部]长)?|多[谢謝](?:你|您|大家)?|thanks?|thank you)[。！.! ]*"
_TRIM = re.compile(_THANKS + r"$", re.I)
_ENDS = re.compile(r"[?？](?:\s*" + _THANKS + r")?$", re.I)
_REQUEST = re.compile(
    r"[请請][问問]|想[问問]|能否|能不能|可否|有哪些|採取哪些|采取哪些|怎[么麼]看|有何(?:展望|考[虑慮]|意[见見]|[评評][论論])|"
    r"[请請].{0,14}(?:介[绍紹]|[说說]明|分析|解[读讀]|展望|[总總][结結]|回[顾顧]|解[释釋]|[证證][实實]|回[应應]|[评評][价價])|如何看"
)
_NEW_REQUEST = re.compile(
    r"(?:^|[。！？，,：:]\s*)(?:[请請][问問]|[请請](?:[发發]言人|[简簡]要)|"
    r"(?:我|也)?想[问問]|[请請](?:你|您|再)?(?:介[绍紹]|[说說]明|解[读讀]|回[顾顧]|[总總][结結]))[^。！!]{1,115}[。！!]?\s*$"
)
_SPOKEN_QUERY = re.compile(
    r"^(?:[（(]?(?:有[关關]|[关關][于於]).{0,65})?(?:(?:其[实實]|那[么麼]|[请請][问問]|[这這][样樣]|你[們们]?|您|政府)[，, ]*){0,3}"
    r"(?:[会會]否|是不是|可不可以|有冇|能不能|[会會]不[会會])"
)
_PIVOT = re.compile(
    r"^(?:下一个问题|我们请下一位|有请|换个话题|会议到此|散会|这个问题先跳过|"
    r"下一個問題|我們請下一位|有請|換個話題|會議到此|散會|這個問題先跳過|"
    r"next (?:topic|question|speaker)|let'?s move on|we(?:'re| are) out of time|#\w+)",
    re.I,
)
_SIGNAL = re.compile(
    r"^(?:(?:谢谢|感谢|謝謝|感謝|多謝).{0,15}(?:提[问問]|[问問][题題]|[关關]注)|回答|[关關][于於]|你提到|您提到|"
    r"是的|不是|还没|不确定|目前无法|暂时|没有|可以|不能|同意|不同意|不知道|我不清楚|我来|我负责|负责人|我们将|已经|我会|"
    r"尚未|還沒|不確定|暫時|沒有|我們將|已經|我會|我負責|負責人|"
    r"今天|明天|[后後]天|[本下这這]?[周週][一二三四五六日天]|[0-9]+|"
    r"(?:thank(?:s| you).{0,12}question|yes|no|sure|not yet|we will|i don't know|it is|the answer)\b)",
    re.I,
)
_ACK = re.compile(
    r"^(?:好的?|嗯+|(?:[谢謝]{2}|多[谢謝])(?:[您你]|[您你]的提[问問])?|感[谢謝](?:你|您)的提[问問]|ok(?:ay)?|thank you|thanks|thanks for the question)[\s!。！.]*$",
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
        or _SPOKEN_QUERY.search(text)
        or (("？" in text or "?" in text or "如何" in text) and _TRIM.search(text))
        or (
            _REQUEST.search(text)
            and not re.search(r"(?:你的|您的|這個|这个)提[问問]|我[来來]回答", text[:25])
        )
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
        # A respondent may discuss whether a plan is feasible. Only a
        # direct question/request boundary should suppress their statement.
        if re.match(
            r"^(?:我|我們|我们)(?:有|還有|还有)?(?:一|二|兩|两|三|幾|几|[123])[個个][問问][題题]",
            body,
        ):
            break
        if (
            _SPOKEN_QUERY.search(body)
            or _NEW_REQUEST.search(_TRIM.sub("", body).strip())
            or (_TRIM.search(body) and re.search(r"[?？][^?？]{0,48}$", body))
        ):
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
                r"[?？]|为什[么麼]|怎[么麼]|[谁誰]|何[时時]|多少|[几幾][号號]|怎[样樣]|哪[里裡]|是否|能否|是什[么麼]",
                question,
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
