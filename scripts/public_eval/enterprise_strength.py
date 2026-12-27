"""Numerical differences in assertion strength, anchored to a retained predicate.

Features describe the transformation, not the company or subject. The
classifier can run in a standard Python installation without an ML runtime.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio.evidence_alignment import mapping, scan
from scripts.public_eval.enterprise_lexical import compatible

BRANCHES = {
    "intent": "plan",
    "goal": "plan",
    "proposal": "plan",
    "outlook": "time",
    "future": "time",
    "ability": "potential",
    "probable": "potential",
    "conditional": "conditional",
    "pending": "pending",
    "estimate": "quantity",
    "bound": "quantity",
    "limited": "scope",
    "recurring": "scope",
    "subsidiary": "owner",
    "opinion": "credit",
    "says": "credit",
    "negative": "negative",
    "certain": "settled",
    "done": "settled",
    "current": "settled",
    "absolute": "extent",
    "cause": "cause",
}
# In a dispositional construction 将 can serve the same function as 把.
DISPOSED = re.compile(
    r"[^,。]{1,14}?(?:作为|视为|定为|分为|分成|与|和|同|用于|纳入|进行|改成|改为|相结合|交给|融入|列入)"
)
NUMBER = re.compile(r"[\d%]+")
ANTICIPATED = frozenset({"intent", "goal", "future", "outlook", "proposal", "probable", "ability"})


@dataclass(frozen=True)
class Edit:
    feature: str
    value: float
    cue: str
    anchor: str


def local_strength(text, tag, matches, side):
    # Contiguous retained strings are more informative than isolated
    # characters. Inspect a short window in each direction around the cue.
    start = tag.end if side == 1 else tag.start - 1
    stop = min(tag.right, start + 16) if side == 1 else max(tag.left - 1, start - 11)
    longest = prior = 0.0
    last = None
    best = None
    for gap, index in enumerate(range(start, stop, side)):
        j = matches.get(index)
        if j is None:
            prior = 0.0
            last = None
            continue
        prior = prior + 1 if last is not None and j == last + side else 1.0
        last = j
        pos = gap - int(prior) + 1
        evidence = min(prior / 4, 1.0) / (1 + 0.08 * pos)
        if evidence > longest:
            longest = evidence
            first = index - (int(prior) - 1) * side
            best = (min(index, first), max(index, first) + 1, j - (int(prior) - 1) * side)
    if best is None:
        return 0.0, None, ""
    a, b, p = best
    return longest, p, text[a:b]


def echoed(tag, other, position):
    if position is None:
        return False
    return any(
        v.kind == tag.kind and v.left <= position < v.right and abs(v.start - position) <= 18
        for v in other
    )


def adjacent_number(text, tag):
    # Do not treat an omitted numerical detail as a change of its bound.
    local = text[max(tag.left, tag.start - 7) : min(tag.end + 8, tag.right)]
    return max(NUMBER.findall(local), key=len, default="")


def edits(source, draft):
    a, src = scan(source)
    b, dst = scan(draft)
    if not a or not b or a == b or len(a) > 600 or len(b) > 800:
        return
    ab, ba = mapping(a, b)
    for role, base, other, tags, opposite, correspondence in (
        ("lost", a, b, src, dst, ab),
        ("introduced", b, a, dst, src, ba),
    ):
        for t in tags:
            term = base[t.start : t.end]
            if all(x in correspondence for x in range(t.start, t.end)):
                continue
            if term == "将" and DISPOSED.match(base[t.end : t.right]):
                continue
            left, i, left_word = local_strength(base, t, correspondence, -1)
            right, j, right_word = local_strength(base, t, correspondence, 1)
            if echoed(t, opposite, j) or echoed(t, opposite, i):
                continue
            kind = BRANCHES[t.kind]
            if kind == "quantity":
                number = adjacent_number(base, t)
                if not number or number not in other:
                    continue
            # A cue may be replaced by a synonym. Resolve the nearest
            # compatible operator only in the same aligned clause.
            anchor = j if right >= 0.40 else i
            if anchor is None:
                continue
            around = [
                q for q in opposite if q.left <= anchor < q.right and abs(q.start - anchor) <= 18
            ]
            near = any(compatible(t.kind, q.kind) for q in around)
            preserve = any(q.kind in ANTICIPATED for q in around) and t.kind in ANTICIPATED
            association = max(right, left * 0.45)
            if kind in {"quantity", "settled", "extent"}:
                association = max(left, right)
            if t.kind in {"opinion", "says", "proposal"}:
                association = max(left, right)
            if near:
                association *= 0.12
            elif preserve:
                association *= 0.33
            word = right_word if right >= 0.4 else left_word
            if not word or association <= 0:
                continue
            yield Edit(role + "." + kind, association, term, word)
            yield Edit(role + "." + t.kind + ".cue", association, term, word)
            if role == "lost":
                if any(q.kind in {"done", "current", "certain", "absolute"} for q in around):
                    yield Edit("strengthened." + kind, association, term, word)
                if t.kind in ANTICIPATED:
                    yield Edit("shift", association, term, word)
                    yield Edit("overlap." + kind, min(left, right, association), term, word)
                if j is not None and right >= 0.40:
                    position = next((v.left for v in around if v.left <= j < v.right), 0)
                    prefix = other[max(position, j - 4) : j]
                    if i is not None and i < j and j - i < 4 or not prefix:
                        yield Edit("joined." + kind, association, term, word)


def values(source, claim):
    result = {}
    for e in edits(source, claim):
        result[e.feature] = max(result.get(e.feature, 0.0), e.value)
    return result
