"""Recall conversational commitments for review without assigning work to anyone."""

import math
import re

from meeting_agent.studio.commitments import is_floor_announcement, protocol_noise, speech_status

_MODAL = re.compile(
    r"\b(?P<subject>i|we) (?P<modal>ll|will|could|can|might|would|should|shall|"
    r"need to|have to|gotta|(?:m|am|re|are) (?:gonna|going to|planning to|working on|willing to|happy to|supposed to))\b|"
    r"\b(?P<let>let me|let s|count on me|leave it to me|my responsibility)\b"
)
_DO = re.compile(
    r"\b(?:add|address|analyze|ask|bring|build|call|change|check|clean|collect|come up|contact|"
    r"continue|create|develop|discuss|distribute|do|double check|draft|draw|email|enter|evaluate|"
    r"experiment|figure|find|finish|fix|follow|forward|get|give|implement|include|investigate|"
    r"invite|keep|let|list|look|make|meet|merge|modify|organize|pass|plan|post|prepare|provide|"
    r"put|read|record|redo|report|review|revise|run|schedule|send|set|share|show|start|study|"
    r"submit|take|talk|test|try|update|use|work|write)\b"
)
_CONCRETE = re.compile(
    r"\b(?:add|ask|bring|build|call|check|collect|contact|create|draft|draw|email|enter|"
    r"experiment|figure out|find out|finish|fix|follow up|forward|get back|implement|investigate|"
    r"look (?:at|into)|make sure|post|prepare|provide|put|read|record|report|review|run|schedule|"
    r"send|set up|share|start|study|submit|talk to|test|update|upload|work on|write)\b"
)
_WHEN = re.compile(
    r"\b(?:tomorrow|next|friday|monday|week|tonight|by the|later|today|after|before|as soon as|at some point|end of)\b"
)
_HYPOTHESIS = re.compile(
    r"\b(?:example|suppose|imagine|assuming|say that|quotation|quoted|said|thought|hypothetical|pretend|used to|would have)\b"
)
_CAVEAT = re.compile(
    r"\b(?:if|maybe|perhaps|probably|might|could|possibly|guess|think|would|try|hope|want)\b"
)
_NEGATIVE = re.compile(r"\b(?:not|never|won t|don t|can t|didn t|no longer|already|avoid)\b")
_ABSTRACT = re.compile(
    r"^(?:be\b|have\b|say\b|see\b|know\b|feel\b|mean\b|bet\b|tell you\b|think\b|agree\b|hope\b|understand\b|remember\b|hear\b|want\b|go (?:on|ahead\b)|ask (?:a|one|another) question)"
)
_ACK = re.compile(
    r"^(?:ok|okay|yeah|thanks|thank|great|good|fine|cool|right|sure|perfect|excellent|sounds good|wonderful|yes)\b"
)
_FLOOR = re.compile(
    r"\b(?:the floor|the audience|next speaker|thank you|have (?:a|one) (?:more )?question|your question|move on|call on|take a (?:break|vote)|be brief|share (?:my|the) screen|hear me)\b"
)
_PREFIX = re.compile(
    r"^(?:(?:just|probably|maybe|go ahead and|also|definitely|certainly|then|try to|actually|have to|sort of|kind of|uh|um|well|i ll|we ll) ){1,6}"
)
_SUBJECT = re.compile(r"\b(?:i|we|let|my|leave|count)\b", re.I)


def lexical(text):
    text = re.sub(r"\{(?:disfmarker|pause|vocalsound)\}", " ", text.lower())
    return " ".join(re.findall("[a-z]+", text))


def evidence(turns):
    rows = {}
    n = len(turns)
    for i, t in enumerate(turns):
        raw = t["text"]
        if protocol_noise(t) or not _SUBJECT.search(raw) or raw.lstrip().startswith("#"):
            continue
        if is_floor_announcement(raw):
            continue
        value = lexical(raw)
        matches = list(_MODAL.finditer(value))
        if not matches:
            continue
        # Prefer a volunteered personal action over a nearby collective forecast.
        m = max(
            matches,
            key=lambda t: (
                t["subject"] == "i" and t["modal"] in {"ll", "will"},
                t["modal"] in {"ll", "will"},
            ),
        )
        modal = m["modal"] or ""
        lead = value[: m.start()]
        tail = value[m.end() :].strip()
        body = _PREFIX.sub("", tail)
        if re.search(r"^(?:not|never|no longer|decline|refrain)\b", body) or re.search(
            r"\b(?:already (?:sent|done|completed|finished|submitted|delivered)|cancelled|canceled|"
            r"withdrawn|no longer needed|no need|decided not to|won t be (?:sending|doing))\b",
            value,
        ):
            continue
        before = turns[i - 1] if i and turns[i - 1].get("part") == t.get("part") else {}
        after = turns[i + 1] if i + 1 < n and turns[i + 1].get("part") == t.get("part") else {}
        individual = m["subject"] == "i"
        firm = modal in {"ll", "will"}
        work = bool(_CONCRETE.search(body))
        time = bool(_WHEN.search(value))
        rows[i] = (
            individual,
            m["subject"] == "we",
            m["let"] == "let me",
            m["let"] == "let s",
            modal == "ll",
            modal == "will",
            modal == "can",
            modal == "could",
            modal == "would",
            modal == "should",
            modal in {"need to", "have to", "gotta"},
            "gonna" in modal or "going to" in modal,
            "working" in modal,
            len(matches) > 1,
            individual and firm,
            len(lead) < 14,
            min(1, len(lead) / 120),
            min(1, len(body) / 100),
            len(body.split()) < 2,
            len(body.split()) < 5,
            bool(_ABSTRACT.search(body)),
            bool(_DO.match(body)),
            bool(_DO.search(body)),
            bool(_CONCRETE.match(body)),
            work,
            bool(_HYPOTHESIS.search(value)),
            bool(_CAVEAT.search(value)),
            bool(_NEGATIVE.search(value)),
            bool(_FLOOR.search(value)),
            "?" in raw,
            time,
            time and work,
            "?" in before.get("text", ""),
            bool(_ACK.search(lexical(after.get("text", "")))),
            bool(t.get("speaker") and t.get("speaker") == before.get("speaker")),
            bool(t.get("speaker") and t.get("speaker") == after.get("speaker")),
            i / n,
            bool(
                re.search(
                    r"\b(?:file|copy|report|notes|plan|results|meeting|list|presentation|summary|paper|document|write up|email|information|data|version|schedule|code)\b",
                    body,
                )
            ),
            bool(re.search(r"\b(?:them|him|her|you|everyone|somebody)\b", body)),
            bool(re.search(r"\b(?:that|it|this)\b", body)),
            bool(
                re.search(
                    r"\b(?:asked|could you|will you|can you|please|can somebody|who|make sure|need to)\b",
                    lexical(before.get("text", "")),
                )
            ),
        )
    return rows


def score(features, coefficients):
    return {
        i: 1
        / (
            1
            + math.exp(
                -coefficients[0]
                - math.fsum(x * w for x, w in zip(row, coefficients[1:], strict=True))
            )
        )
        for i, row in features.items()
    }


def choose(scores, threshold, skip, limit=6):
    return [
        i
        for i in sorted(scores, key=lambda i: -scores[i])
        if scores[i] >= threshold and i not in skip
    ][:limit]


_FOLLOWUP_REQUEST = re.compile(
    r"^(?:(?:please|to)\s+|(?P<actor>@?[a-z][a-z0-9_.-]{1,35}(?: [a-z]{1,22})?)\s+to\s+)?"
    r"(?:ping|email|send|forward|notify|circulate|prepare|submit|share|draft|file|create|add|remind|clean up|"
    r"publish|update|review|reopen|follow[ -]up(?: (?:on|with))?|respond to|reply to|check with|investigate|"
    r"coordinate|schedule|verify|contact|organize|organise|merge|upload|release|write up|"
    r"revise|distribute|document)\s+(?P<subject>.+)$",
    re.I,
)
_NOT_A_DIRECTIVE = re.compile(
    r"(?:^|\s)(?:already|should|won't|not|don't|never|maybe|might|could|would|yesterday)\b|"
    r"^(?:the |my )?screen\b|^(?:minutes|notes) (?:are|will|have|were)\b|"
    r"^(?:this|that|it|one|now|here|there|later|soon|you|me|us)[.! ]*$|"
    r"^(?:and|or|for|of|on|in|is|was|are)\b",
    re.I,
)


def _directive(turn):
    line = re.sub(r"^(?:owner|assignee|负责人)\s*[:：]\s*", "", turn["text"].strip(), flags=re.I)
    if (
        not 10 <= len(line) <= 220
        or protocol_noise(turn)
        or re.search(r"[?？]|^#|^https?://", line)
        or speech_status(line) != "ordinary"
    ):
        return False
    m = _FOLLOWUP_REQUEST.match(line)
    if not m or (not turn.get("speaker") and not m["actor"]):
        return False
    if m["actor"] and re.search(
        r"\b(?:to|have|need|going|want|try|should|we|they|not|ought|had|like|you|how|plan|way|used|able|important|hard|difficult|possible|easy|time)\b",
        m["actor"],
        re.I,
    ):
        return False
    if re.search(
        r"^(?:\{pause\}\s*)?(?:all of )?(?:them|it|this|that)\b|\b(?:a|an|the|of|to)\s*$",
        m["subject"],
        re.I,
    ):
        return False
    if (
        len(m["subject"]) < 4
        or _NOT_A_DIRECTIVE.search(m["subject"])
        or _FLOOR.search(re.sub(r"\bthe floor plans?\b", "", line, flags=re.I))
    ):
        return False
    return True


def review_cues(turns, actions):
    """Only surface pointers. They are neither tasks nor executable payloads."""
    from meeting_agent.studio.promise_weights import COEFFICIENTS, THRESHOLD

    seen = {r for action in actions for r in action["refs"]}
    skip = {i for i, t in enumerate(turns) if t["id"] in seen}
    ranked = score(evidence(turns), COEFFICIENTS)
    indexes = choose(ranked, THRESHOLD, skip)
    return [{"ref": turns[i]["id"]} for i in indexes]


def request_cues(turns, actions, review, ignored=()):
    """Fill spare slots with uncategorised requests, never displace an existing proposal."""
    used = (
        {r for action in actions for r in action["refs"]}
        | {v["ref"] for v in review}
        | set(ignored)
    )
    cues = []
    for t in turns:
        if len(cues) + len(review) >= 6:
            break
        if t["id"] not in used and _directive(t):
            # Never infer who accepted a direction from who happened to say it.
            cues.append({"ref": t["id"], "kind": "request"})
    return cues
