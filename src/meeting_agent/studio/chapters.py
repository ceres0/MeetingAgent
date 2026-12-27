"""Meeting-local chapter navigation. Titles are short attributed excerpts."""

import math
import re
from bisect import bisect_left
from collections import Counter
from itertools import groupby

from meeting_agent.studio.boundary import decode, predict, vectors
from meeting_agent.studio.boundary_weights import COEFFICIENTS, OFFSET, STRENGTH
from meeting_agent.studio.commitments import protocol_noise
from meeting_agent.studio.evidence import terms
from meeting_agent.studio.overview import candidates, chinese, polished

_TRANSITION = re.compile(
    r"谢谢|感谢|有请|我们请|欢迎|接下来|下面请|掌声|下一个|换个|大家好|各位好|最后一个|第二个问题|"
    r"\b(?:thank (?:you|our)|next (?:item|topic|question)|move on|turn to|new topic|"
    r"let (?:me|us) (?:turn|move)|hear from|change (?:the )?subject|moving on)\b",
    re.I,
)
_CLOSING = re.compile(
    r"谢谢|感谢|讲完了|就说到这里|回答完毕|谢谢大家|\b(?:thanks?|thank you|that's (?:it|all))\b",
    re.I,
)
_QUESTION = re.compile(r"[?？]|请问|能否|想问|谈谈|介绍一下|如何看|第二点|下面再|另外一个")
_TOPIC = re.compile(r"^#topic\s+(\S.+)$", re.I)


def offsets(turns):
    out = [0]
    for t in turns:
        out.append(out[-1] + len(t["text"]) + 1)
    return out


def features(turns, pos, zh):
    text = "\n".join(t["text"] for t in turns)
    side = 740 if zh else 1800
    people = Counter(t.get("speaker") for t in turns if t.get("speaker"))
    stride = max(1, math.ceil(len(turns) / 480))
    locations = range(1, len(turns), stride)
    result = {}
    for i in locations:
        a, b = turns[i - 1 : i + 1]
        switched = bool(b.get("speaker") and b["speaker"] != a.get("speaker"))
        got_floor = people.get(b.get("speaker"), 0)
        logistic = bool(_TRANSITION.search(b["text"][:60]))
        closing = bool(_CLOSING.search(a["text"][-40:]))
        question = bool(_QUESTION.search(b["text"][:190]))
        signal = (
            0.20 * switched
            + 0.42 * logistic
            + 0.22 * closing
            + 0.12 * question
            + 0.08 * (switched and got_floor >= len(turns) * 0.15)
        )
        boundary = pos[i]
        left = set(terms(text[max(0, boundary - side) : boundary]))
        right = set(terms(text[boundary : boundary + side]))
        overlap = len(left & right) / max(1, math.sqrt(len(left) * len(right)))
        result[i] = (signal, overlap)
    return result


def locate(pos, signals, count, mode):
    if count < 2:
        return []
    step = pos[-1] / count
    result = []
    for j in range(1, count):
        target = step * j
        lo = bisect_left(pos, target - step * 0.49)
        hi = bisect_left(pos, target + step * 0.49)
        available = [
            i
            for i in range(lo, hi)
            if i in signals and (not result or pos[i] - pos[result[-1]] > step * 0.32)
        ]

        def value(i, target=target):
            cue, sim = signals[i]
            return (
                -abs(pos[i] - target) / step * 0.50
                + (0.0 if mode in {"lexical", "uniform"} else cue)
                - (0.0 if mode in {"cues", "uniform"} else sim * 3.2)
            )

        if available:
            result.append(max(available, key=value))
    return result


def splits(turns):
    zh = chinese(turns)
    pos = offsets(turns)
    if zh:
        if pos[-1] < 1250:
            return []
        return decode(
            pos, predict(vectors(turns, pos), COEFFICIENTS), offset=OFFSET, strength=STRENGTH
        )
    count = min(24, len(turns), max(1, round(pos[-1] / 6600)))
    if count < 2:
        return []
    return locate(pos, features(turns, pos, zh), count, "combined")


def _caption(group, explicit):
    if explicit:
        return explicit[1], group[0]["id"]
    pool = [c for c in candidates(group, chinese(group)) if not c.logistical]
    if pool:
        # The overall introduction is already visible above the agenda.
        # Prefer content over a sentence announcing what will be discussed.
        body = [
            c
            for c in pool
            if not re.match(
                r"^(?:今天|本次|本场|我们今天).{0,16}(?:讨论|评审|议程|重点)|^(?:today |we (?:will|are going to) (?:discuss|review))",
                c.text,
                re.I,
            )
        ]
        choice = max(body or pool, key=polished)
        return choice.text, choice.ref
    chosen = next((t for t in group if not protocol_noise(t)), group[0])
    return chosen["text"], chosen["id"]


def _intact(file, points):
    def row(t):
        w = t.get("word", {})
        if "group" in w:
            return "section", w["group"]
        if "table" in w:
            return w["table"], w["row"]
        return None

    starts = []
    point = 0
    for i, t in enumerate(file):
        if i == 0 or not row(t) or row(t) != row(file[i - 1]):
            point = i
        starts.append(point)
    return sorted({starts[i] for i in points})


def outline(turns):
    """Contiguous coverage. No segment may span two source files."""
    groups = []
    for part, iterator in groupby(turns, key=lambda t: t["part"]):
        file = list(iterator)
        # A provider may repeat an agenda title for every utterance or mark
        # only the first one. Do not use topic metadata for evidence or QA.
        explicit = []
        previous = None
        for i, t in enumerate(file):
            topic = t.get("topic")
            marker = _TOPIC.match(t["text"])
            if marker or (topic and previous != topic):
                explicit.append(i)
                previous = topic or marker[1]
        if 1 <= len(explicit) <= 40 and any(explicit):
            points = [0, *(i for i in explicit if i)]
        else:
            points = [0, *splits(file)]
        if any("word" in t for t in file):
            points = _intact(file, points)
        for i, start in enumerate(points):
            end = points[i + 1] if i + 1 < len(points) else len(file)
            groups.append((part, file[start:end]))
    if len(groups) < 2:
        return []
    rows = []
    for num, (part, group) in enumerate(groups, 1):
        heading = _TOPIC.match(group[0]["text"])
        text, anchor = _caption(group, heading)
        limit = 68 if chinese(group) else 125
        if len(text) > limit:
            stop = max(text.rfind(k, limit // 2, limit) for k in "。，；,; ")
            text = text[: stop if stop > 0 else limit].rstrip() + "…"
        rows.append(
            {
                "number": num,
                "part": part,
                "first": group[0]["id"],
                "last": group[-1]["id"],
                "turn_count": len(group),
                "excerpt": text,
                "ref": anchor,
                "kind": "agenda"
                if heading
                else "provided"
                if group[0].get("topic")
                else "automatic",
                **({"title": group[0]["topic"][:160]} if group[0].get("topic") else {}),
            }
        )
    return rows


def select_section(doc, start, rows=None):
    """Resolve the current boundary on the server, with original turn IDs."""
    from meeting_agent.storage import Conflict

    if rows is None:
        rows = outline(doc["turns"])
    row = next((r for r in rows if r["first"] == start), None)
    if not row:
        raise Conflict("chapter no longer present", "stale_chapter")
    idx = next(i for i, t in enumerate(doc["turns"]) if t["id"] == start)
    turns = doc["turns"][idx : idx + row["turn_count"]]
    speakers = Counter(t["speaker"] for t in turns if t.get("speaker"))
    return {**doc, "turns": turns, "speakers": dict(speakers)}, row
