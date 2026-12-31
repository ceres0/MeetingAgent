"""Choose distinct replies first. Grow only contiguous slices of each cited turn."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from meeting_agent.storage import _hash
from meeting_agent.studio import evidence_generation as legacy
from meeting_agent.studio import evidence_index as ix
from meeting_agent.studio import intelligence as base
from meeting_agent.studio.gateway import AgentError

BUDGET = 320
MAX_SPAN = 212
QUESTION = re.compile(r"[?？][。！!？?”’」』）)]*$|^(?:请问|想问|你觉得|您觉得|请介绍)")
LIMITATION = re.compile(
    r"如果|除非|只有|前提|取决于|尚未|仍需|还需|未经|不代表|不能|不意味着|尚不|暂不|为准|并非|并未|未定|待定|还没有|没有确定|才会|才可以|才考虑"
)
BACK = re.compile(
    r"^(?:因此|这[个些项种样就也才是]|上述|其[中次]|所以|那么|否则|届时|才[会能]|第二|二是|另外|与此同时|在此|相反|而且|由此)"
)
FORWARD = re.compile(
    r"^(?:但|不过|然而|除非|前提|只是|实际上|具体|需要[强说注]|也就是|其中|同时|目前还|这并|否则|更正|第二|二是|另外)"
)
ACTION = re.compile(
    r"负责|推出|提出|采用|支持|合作|使用|落地|实施|调整|提供|降低|提升|成本|增长|提高|建设|开发|计划|目标|试点|已经|实现|我们|公司|目前"
)
STOP = re.compile(r"^(?:好[的啊]?|对|是的|谢谢.{0,6}|非常感谢.{0,6}|明白了|大家好)[。！! ]*$")


@dataclass(frozen=True)
class Window:
    first: int
    last: int
    anchor: int
    score: float


def sentence_score(sentence, query, counts):
    line = sentence.text
    words = legacy.grams(line)
    topical = min(len(words & query), 4)
    overlap = sum(min(counts[w] - 1, 3) for w in words) / max(1, len(words))
    return (
        min(len(line), 90) / 75
        + min(overlap, 1)
        + topical * 0.55
        + 0.36 * bool(ACTION.search(line))
        + 0.32 * bool(LIMITATION.search(line))
    )


def answer(s):
    return len(s.text) >= 7 and not QUESTION.search(s.text) and not STOP.search(s.text)


def excerpt(index, source, window):
    a = index[window.first]
    b = index[window.last]
    if a.ref != b.ref or a.offset >= b.end:
        raise AgentError("invalid_citation")
    return {"refs": [a.ref], "text": source[a.ref][a.offset : b.end]}


def rank(index, ids, question, method):
    # Votes are restricted to a known sentence in the actual outgoing document.
    candidates = defaultdict(list)
    query = legacy.grams(question)
    counts = Counter(w for s in index.values() for w in legacy.grams(s.text))
    last = {s.ref: s.text for s in index.values()}
    for pos, n in enumerate(ids):
        s = index[n]
        if not answer(s) or (method != "direct" and QUESTION.search(last[s.ref])):
            continue
        score = sentence_score(s, query, counts)
        if method == "direct":
            score = len(ids) - pos
        elif method != "fixed":
            score += 0.12 * max(0, 6 - pos)
        candidates[s.ref].append((score, n))
    ranked = []
    for pool in candidates.values():
        score, n = max(pool, key=lambda x: x[0])
        score += 0.3 * min(2, len(pool) - 1) if method not in ("fixed", "direct") else 0
        ranked.append(Window(n, n, n, score))
    return sorted(ranked, key=lambda v: -v.score)


def expand(index, anchors, votes, limit):
    windows = anchors[:]
    remaining = limit - sum(len(index[w.anchor].text) for w in windows)
    while remaining > 0:
        best = None
        for i, w in enumerate(windows):
            if w.last - w.first >= 2:
                continue
            for n in (w.first - 1, w.last + 1):
                s = index.get(n)
                a, b = index[w.first], index[w.last]
                if s is None or s.ref != a.ref or QUESTION.search(s.text) or STOP.search(s.text):
                    continue
                left = n < w.first
                extra = a.offset - s.offset if left else s.end - b.end
                if extra > remaining or b.end - a.offset + extra > MAX_SPAN:
                    continue
                dependency = (
                    (BACK.search(a.text) or LIMITATION.search(s.text))
                    if left
                    else (FORWARD.search(s.text) or LIMITATION.search(s.text))
                )
                merit = (
                    4 * bool(dependency)
                    + 2 * (n in votes)
                    + bool(ACTION.search(s.text))
                    + 0.5 * (w.first == w.last)
                    + min(len(s.text), 64) / 100
                    - extra / 200
                )
                if best is None or merit > best[0]:
                    best = (merit, i, n, extra)
        if not best:
            break
        _, i, n, extra = best
        w = windows[i]
        windows[i] = Window(min(w.first, n), max(w.last, n), w.anchor, w.score)
        remaining -= extra
    return windows


def select(raw, turns, question, *, method="context", limit=BUDGET):
    index, _ = ix.build(turns)
    source = {ref: text for ref, _, text in turns}
    ids = list(index) if method == "fixed" else ix.validate(raw, index)
    ranked = rank(index, ids, question, method)
    picked = []
    speakers = set()
    remaining = limit
    while ranked and len(picked) < 3:

        def utility(w):
            who = index[w.anchor].speaker
            return w.score + 0.65 * bool(who and who not in speakers and method != "direct")

        w = max(ranked, key=utility)
        ranked.remove(w)
        anchor = index[w.anchor]
        if len(anchor.text) > min(remaining, MAX_SPAN):
            continue
        picked.append(w)
        speakers.add(anchor.speaker)
        remaining -= len(anchor.text)
    if method in ("context", "fixed"):
        picked = expand(index, picked, set(ids) if method == "context" else set(), limit)
    return {"items": [excerpt(index, source, w) for w in sorted(picked, key=lambda w: w.first)]}


def eligible(payload, plan):
    if not legacy.eligible(payload, plan) or not 4 <= len(plan.turns) <= 12:
        return False
    turns = plan.windows[0]
    if ix.RESERVED.search(plan.wire_question) or any(
        ix.RESERVED.search(name or "") for _, name, _ in turns
    ):
        return False
    if sum(len(t) for _, _, t in turns) > 2400:
        return False
    index, _ = ix.build(turns)
    last = {s.ref: s.text for s in index.values()}
    return any(
        answer(s) and not QUESTION.search(last[s.ref]) and len(s.text) <= MAX_SPAN
        for s in index.values()
    )


def prepare(doc, payload, gateway, workspace, verifier=None):
    plan = legacy.prepare(doc, payload, gateway, workspace, verifier)
    if eligible(payload, plan):
        _, wire = ix.build(plan.windows[0])
        view = plan.preview
        view["generation"] = ix.PROFILE
        view["disclosure"]["turns"] = wire
        view["characters"] = sum(len(t) for _, _, t in wire)
        view["preview_hash"] = _hash([view["preview_hash"], ix.PROFILE, ix.PROMPT, wire, BUDGET])
    return plan


class IndexGateway:
    def __init__(self, gateway, wire):
        self.provider = gateway.provider
        self.gateway = gateway
        self.wire = wire

    def complete(self, model, system, data, limit):
        prefix = base.POLICY + base.QUESTION
        if not system.startswith(prefix) or self.wire != ix.build(data["turns"])[1]:
            raise AgentError("invalid_tool_input")
        raw, count = self.gateway.complete(
            model, ix.PROMPT + system[len(prefix) :], dict(data, turns=self.wire), limit
        )
        return select(raw, data["turns"], data["question"]), count


def generate(gateway, doc, payload, plan, progress, verifier=None):
    if plan.preview.get("generation") != ix.PROFILE:
        return legacy.generate(gateway, doc, payload, plan, progress, verifier)
    disclosure = plan.preview["disclosure"]
    if (
        plan.wire_question != disclosure["question"]
        or doc["meeting_date"] != disclosure["meeting_date"]
        or doc["meeting_timezone"] != disclosure["timezone"]
    ):
        raise AgentError("invalid_tool_input")
    proxy = IndexGateway(gateway, plan.preview["disclosure"]["turns"])
    result = base.generate(proxy, doc, payload, plan, progress, verifier)
    result["generation"] = ix.PROFILE
    return result
