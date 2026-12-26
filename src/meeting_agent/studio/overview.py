"""Extractive meeting overviews: score actual sentences, suppress logistics,
and spend a bounded display budget on distinct, independently useful evidence.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

from meeting_agent.studio.commitments import protocol_noise
from meeting_agent.studio.evidence import terms

_SPLIT = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+(?=[A-Z])|\n+")
_CJK = re.compile("[\u3400-\u9fff]")
_PROCESS = re.compile(
    r"谢谢|感谢|各位.{0,12}好|欢迎|有请|很高兴|自我介绍|接下来.{0,10}(?:请|介绍|掌声)|掌声|"
    r"接下来有请|开场|举手|下一个问题|发言时间|问候|新闻发布会|主持人|会议开始|屏幕共享|"
    r"\b(?:thank(?:s| you)|good (?:morning|afternoon|evening)|welcome|please (?:be|call|close|open|state|come)|"
    r"your name|call (?:the|this) meeting|please proceed|go ahead|all in favor|seconded|"
    r"roll call|order of business|public comment|speaking time|press (?:the|your)|"
    r"any objections|item number|you have (?:\w+ )?minutes?|time is up)\b",
    re.I,
)
_EMPTY = re.compile(r"^(?:\{[^}]+\}|\[[^]]+\]|#\w+\b|https?://|<[^>]+>|\+1|[-.\s]+$)")
_SIGNAL = re.compile(
    r"关键|核心|原因|因为|主要|意味着|结果|首先|因此|需要|目标|认为|影响|优点|优势|挑战|问题在于|采取|推进|"
    r"\b(?:propos(?:e|al|ed)|implement|change|increase|reduce|provide|recommendation|"
    r"authorize|approve|funding|budget|agreement|ordinance|amend|resolution|report|"
    r"result|suggest|because|goal|project|plan|challenge|issue|problems?)\b",
    re.I,
)
_CRITICAL = re.compile(
    r"最终决定|正式确定|更正|撤销|延期|全票通过|\b(?:resolution:|#agreed|we (?:decided|agreed)|motion (?:carries|passed))",
    re.I,
)
_NOISE = {
    "这个",
    "现在",
    "因为",
    "一些",
    "今天",
    "可能",
    "一个",
    "那个",
    "然后",
    "的话",
    "就是",
    "这么",
    "大家",
    "觉得",
    "其实",
    "可以",
    "自己",
    "还是",
    "来讲",
    "来说",
    "非常",
    "所以",
    "他们",
    "它的",
    "这种",
    "什么",
    "里面",
    "但是",
    "通过",
    "对于",
    "进行",
    "包括",
    "问题",
    "我们",
    "还有",
    "这样",
    "或者",
    "the",
    "going",
    "get",
    "think",
    "one",
    "would",
    "know",
    "need",
    "lot",
    "right",
    "today",
    "thing",
    "something",
    "very",
    "go",
    "time",
    "here",
    "thanks",
    "thank",
    "you",
    "people",
    "council",
    "please",
    "name",
    "good",
    "yes",
    "uh",
    "really",
    "like",
    "make",
    "also",
    "just",
    "kind",
    "want",
    "let",
    "say",
    "many",
    "committee",
    "see",
}


@dataclass
class Candidate:
    ref: str
    text: str
    ordinal: int
    features: set
    score: float
    logistical: bool
    critical: bool


def _fragments(text, limit):
    """Retain terminal clauses in long ASR paragraphs without crossing turn boundaries."""
    for piece in _SPLIT.split(text):
        piece = piece.strip()
        while len(piece) > limit:
            cut = max(piece.rfind(c, limit // 2, limit) for c in ("；", "，", ";", ",", " "))
            end = cut + 1 if cut >= 0 else limit
            yield piece[:end].strip()
            piece = piece[end:].strip()
        if piece:
            yield piece


def candidates(turns, zh):
    result = []
    count = Counter()
    limit = 175 if zh else 300
    for i, t in enumerate(turns):
        if protocol_noise(t):
            continue
        for frag in _fragments(t["text"], limit):
            if len(frag) < (11 if zh else 24) or _EMPTY.match(frag) or frag.endswith(("?", "？")):
                continue
            words = {w for w in terms(frag) if w not in _NOISE}
            if len(words) < (5 if zh else 3):
                continue
            count.update(words)
            result.append(
                Candidate(
                    t["id"],
                    frag,
                    i,
                    words,
                    0.0,
                    bool(_PROCESS.search(frag)),
                    bool(_CRITICAL.search(frag)),
                )
            )
    # A term repeated across many sentences is useful but ubiquitous fillers
    # should not dominate specific repeated concepts.
    n = len(result)
    weight = {
        t: (math.log1p(freq) ** 1.6) * math.log((n + 2) / (freq + 0.5)) for t, freq in count.items()
    }
    for c in result:
        topical = math.fsum(weight[t] for t in c.features) / (len(c.features) ** 0.62)
        signal = 1.15 if _SIGNAL.search(c.text) else 1.0
        if re.search(r"\d+(?:\.\d+)?(?:%|万|亿|人|个|家|项|\s+million)", c.text, re.I):
            signal *= 1.08
        c.score = topical * signal * (1.45 if c.critical else 1.0) * (0.30 if c.logistical else 1.0)
    return result


_FORMAL = re.compile(
    r"\b(?:recommendation to|a[n]? (?:motion|ordinance|resolution) (?:relating|approving|regarding|authorizing|to|for)|"
    r"an act (?:to|relative|relating)|the proposed (?:project|bill|ordinance|resolution)|"
    r"(?:ordinance|order|motion|resolution|petition|request|bill) (?:for|to|approving|amending|relating|regarding|requesting|authorizing)|"
    r"authoriz(?:e|ing) (?:the|an?)|(?:agenda |action )?item (?:is|concerns|regards))\b",
    re.I,
)
_SPEECH = re.compile(
    r"\{(?:pause|disfmarker|vocalsound)\}|\b(?:um|uh|hmm|i mean|you know)\b|啊|那个|就是|这个|对吧|那么|的话|我觉得",
    re.I,
)


def polished(c):
    score = c.score
    if c.text.endswith(("，", ",", ";", "；")):
        score *= 0.76
    elif c.text.endswith(("。", ".", "！", "!")):
        score *= 1.12
    if c.text[0].isascii() and c.text[0].islower():
        score *= 0.67
    score /= 1 + min(6, len(_SPEECH.findall(c.text))) * 0.13
    return score


_RECITAL = re.compile(
    r"\b(?:approv\w*|authoriz\w*|contract|effective|allocation|amend\w*|budget|agreements?|"
    r"accept\w*|chapter|permit|adopt\w*|appoint\w*|docket|ordinance|resolution|"
    r"referred|million|fund(?:ing)?|department|project|plan|district|municipal)\b",
    re.I,
)
_PROCEDURE = re.compile(
    r"^(?:madam (?:secretary|chair)|the next (?:speaker|item)|is there (?:a|any)|i move (?:the|that)|"
    r"it has been moved|i'll (?:go|call)|are there|please close|any (?:questions|comments))\b|"
    r"(?:next (?:speaker|agenda item)|announce the (?:vote|results)|cast your vote|"
    r"just (?:want|wanted) to thank|do we have a second)\b",
    re.I,
)


def extract(pool, zh):
    budget = 420 if zh else 700
    if not pool:
        return []
    ordered = {id(c): i for i, c in enumerate(pool)}
    ranked = sorted(pool, key=lambda c: -polished(c))[:100]
    early = [c for c in pool[:10] if not c.logistical and not _PROCEDURE.search(c.text)]
    formal = next((c for c in early if _FORMAL.search(c.text)), None)
    selected = []
    if formal:
        pos = ordered[id(formal)]
        # Keep the actual motion and any contiguous clauses about its scope.
        selected.append(formal)
        for c in pool[pos + 1 : pos + 3]:
            if c.logistical or _PROCEDURE.search(c.text) or any(c.text == t.text for t in selected):
                break
            if not _RECITAL.search(c.text) and not selected[-1].text.endswith((",", ";")):
                break
            if sum(len(t.text) + 1 for t in selected) + len(c.text) > budget:
                break
            selected.append(c)
    critical = [c for c in pool if c.critical and not c.logistical]
    if critical:
        ranked.insert(0, critical[-1])
    # A formal item deserves space for one independent consequence or decision.
    goal = max(2, len(selected)) if formal else 3
    for c in ranked:
        if len(selected) >= goal:
            break
        if c.logistical or _PROCEDURE.search(c.text) or any(c.text == s.text for s in selected):
            continue
        if any(len(c.features & s.features) / len(c.features) > 0.77 for s in selected):
            continue
        if sum(len(t.text) + 1 for t in selected) + len(c.text) > budget:
            continue
        selected.append(c)
    return [
        {"text": c.text, "refs": [c.ref]} for c in sorted(selected, key=lambda c: ordered[id(c)])
    ]


def chinese(turns):
    sample = "".join(t["text"][:100] for t in turns[:25])
    return len(_CJK.findall(sample)) >= max(1, len(sample) * 0.15)


def overview(turns, *, excluded=()):
    zh = chinese(turns)
    return extract([c for c in candidates(turns, zh) if c.ref not in excluded], zh)
