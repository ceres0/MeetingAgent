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
    # A disabled grouping must not be silently reinstated by adjacency.
    if any(
        "table" in w or "group" in w or w.get("disabled")
        for w in (a.get("word", {}), b.get("word", {}))
    ):
        return False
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


_HANDOFF = re.compile(
    r"(?:请|請|有[请請])(?:下[一位]+|.{1,15}?(?:提[问問]|[发發]言))|"
    r"\b(?:next|final|last|first)\s+question (?:comes|is from|from)\b|\b(?:go ahead|your line is open|unmute yourself)\b|"
    r"\b(?:we(?:['’]ll| will|['’]re going to| are going to)|let['’]s)\s+(?:go (?:next )?to|hear from|move to|try (?:that|one more time)|turn to)\b",
    re.I,
)
_REPEAT = re.compile(
    r"(?:没|沒)[听聽]清|(?:可以|[请請]|能否).{0,15}再[说說講讲]一(?:遍|次)|"
    r"\b(?:repeat|restate|ask again|say that again|say it again)\b.{0,35}(?:question|[?？])|"
    r"\b(?:what was (?:the|your) question|didn['’]t (?:get|catch|hear) (?:that|your question)|breaking up|broke up)\b",
    re.I,
)


def _repeated_respondent(turns, i, *, allow_question=False):
    """Use explicit labels and three other questioners within this document."""
    prompt, reply = turns[i : i + 2]
    title = reply.get("speaker")
    if not title or not reply.get("page") or len(_key(reply["text"])) < 32:
        return False
    if not reply.get("quote", "").startswith(title + ".") or (
        not allow_question and re.search(r"[?？]", reply["text"])
    ):
        return False
    others = set()
    for j, t in enumerate(turns):
        if not j or t.get("speaker") != title or t.get("part") != reply.get("part"):
            continue
        prior = turns[j - 1]
        name = prior.get("speaker")
        if (
            name
            and name not in {title, prompt.get("speaker")}
            and _close(prior, t)
            and _is_question(prior["text"])
            and len(_key(t["text"])) >= 32
            and not _HANDOFF.search(t["text"][:150])
            and not _ENDS.search(t["text"])
        ):
            others.add(name)
            if len(others) >= 3:
                return True
    return False


def _next_question(turns, i):
    """Inspect the incoming speaker's complete lead before citing its first line."""
    if i + 1 >= len(turns) or not _close(turns[i], turns[i + 1]):
        return False
    first = turns[i + 1]
    name = first.get("speaker")
    if not name or not first.get("page") or not first["quote"].startswith(name + "."):
        return False
    parts = [first["text"]]
    for j in range(i + 2, min(i + 6, len(turns))):
        if turns[j].get("speaker") != name or not _close(turns[j - 1], turns[j]):
            break
        parts.append(turns[j]["text"])
    block = " ".join(parts)
    if re.fullmatch(r"(?:ok(?:ay)?,?\s*)?thank you(?: very much)?[.! ]*", block, re.I):
        return True
    asking = re.search(
        r"[?？]|\b(?:I was asking|I wonder(?:ed)? (?:if|whether)|I(?: am|[’\u0027]m) (?:curious|wondering) (?:if|whether|what|how)|I(?: would|[’\u0027]d) like to ask|my question|could you|can you tell|should we)\b",
        block,
        re.I,
    )
    return bool(asking and not _repeated_respondent(turns, i, allow_question=True))


def _replies(turns, i, question, start, *, allow_order):
    prompt = turns[i]
    words = set(terms(question))
    context = set(terms(" ".join(t["text"] for t in turns[start : i + 1])))
    speaker = None
    if _next_question(turns, i):
        return []
    choices = []
    order_hint = None
    for j in range(i + 1, min(i + 6, len(turns))):
        reply = turns[j]
        body = reply["text"].strip()
        if not _close(turns[j - 1], reply) or not body or _PIVOT.search(body):
            break
        if _HANDOFF.search(body[:150]) or _REPEAT.search(body[:180]):
            break
        if speaker is not None and reply.get("speaker") != speaker:
            break
        if _ACK.fullmatch(body):
            continue
        if speaker is None and j > i + 1 and _next_question(turns, j - 1):
            break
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
        direct = bool(
            _SIGNAL.search(body)
            or (
                reply.get("page")
                and speaker == "答复"
                and re.match(
                    r"^(?:答|答复|回答|回复|公司回复|A)\s*[:：]", reply.get("quote", ""), re.I
                )
            )
        )
        if not direct and len(related) < min(2, max(1, len(words) // 4)) and len(overlap) < 3:
            if allow_order and j == i + 1 and _repeated_respondent(turns, i):
                order_hint = (0, j, reply)
            continue
        if len(_key(body)) < 2:
            continue
        relevance = 2 * len(related) + min(5, len(overlap)) + int(direct)
        choices.append((relevance, j, reply))
    inferred = bool(not choices and order_hint)
    if inferred:
        choices.append(order_hint)
    if not choices:
        return []
    # Show at most two excerpts per exchange, so a long reply does not
    # push another response from the same discussion off the screen.
    order = sorted(choices, key=lambda v: (-v[0], v[1]))[:2]
    return [
        {
            "text": excerpt_for_question(t, question),
            "refs": [t["id"]],
            "prompt_ref": prompt["id"],
            **({"turn_order": True} if inferred else {}),
            **(
                {"prompt_refs": [entry["id"] for entry in turns[start : i + 1]]}
                if start != i
                else {}
            ),
        }
        for _, _, t in order
    ]


def _prompt_ranges(turns, key, question):
    """A logical question may span several addressable quotations."""
    matches = []
    multi = len(key) >= 12 and ("?" in question or "？" in question or _REQUEST.search(question))
    raw = []
    for i, t in enumerate(turns):
        line = t["text"]
        normalized = _key(line) if len(line) >= len(key) or multi else ""
        if key in normalized and (
            _is_question(line)
            or (multi and ("?" in line or "？" in line) and len(key) * 4 >= len(normalized) * 3)
        ):
            matches.append((i, i))
        if multi:
            raw.append(normalized)
    if matches or not multi:
        return matches
    for start, t in enumerate(turns):
        if not t.get("speaker") or not raw[start] or key in raw[start]:
            continue
        if key[:10] not in raw[start] and not any(
            raw[start].endswith(key[:j]) for j in range(1, 10)
        ):
            continue
        combined = raw[start]
        for end in range(start + 1, min(len(turns), start + 5)):
            nxt = turns[end]
            if (
                nxt.get("speaker") != t["speaker"]
                or nxt.get("topic")
                or not _close(turns[end - 1], nxt)
            ):
                break
            prior = len(combined)
            combined += raw[end]
            pos = combined.find(key)
            if pos < 0:
                continue
            if pos < len(raw[start]) and pos + len(key) > prior:
                sentence = " ".join(item["text"] for item in turns[start : end + 1])
                if _is_question(sentence) or re.search(r"[?？]", sentence):
                    matches.append((start, end))
            break
    return matches


def exchange(turns, question, *, allow_order=False):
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
    prompts = _prompt_ranges(turns, key, question)
    if not prompts:
        return None
    if asker:
        items = [
            {
                "text": (turns[i].get("speaker") or "发言人未标注")
                + " · "
                + excerpt_for_question(turns[i], question),
                "refs": [t["id"] for t in turns[i : end + 1]],
            }
            for i, end in prompts[-8:]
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
    repeat = []
    for start, i in reversed(prompts[-4:]):
        if (
            i + 1 < len(turns)
            and _close(turns[i], turns[i + 1])
            and _REPEAT.search(turns[i + 1]["text"][:180])
        ):
            repeat.append(
                {
                    "text": excerpt_for_question(turns[i + 1], question, 140),
                    "refs": [turns[i + 1]["id"]],
                }
            )
            continue
        candidates.extend(_replies(turns, i, question, start, allow_order=allow_order))
    return {
        "engine": "local",
        "intent": "dialogue",
        "items": candidates,
        "total": len(candidates),
        "scanned_turns": len(turns),
        "insufficient": not candidates,
        "retrieval": "exchange",
        **({"clarification_requested": True} if repeat and not candidates else {}),
        "related": []
        if candidates
        else repeat[:1]
        + [
            {"text": excerpt_for_question(turns[i], question, 140), "refs": [turns[i]["id"]]}
            for _, i in prompts[-2:]
        ],
    }
