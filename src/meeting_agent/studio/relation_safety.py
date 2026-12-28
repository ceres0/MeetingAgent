"""Sentence-local checks for the release, separate from the frozen trial."""

import re
from collections import Counter

from meeting_agent.studio import semantic_policy as candidate
from meeting_agent.studio.claim_edges import KINDS, PRED, REL, Edge
from meeting_agent.studio.support_graph import view

BOUNDARY = re.compile(r"[。！？；!?;\n]|(?<![0-9])[.](?![0-9])")
PERSON = re.compile(r"[a-z一-鿿]{1,7}(?:部|组|办|方|厂|中心|团队|企业|客户|供应商|部门|公司|集团)")


# Return per-clause endpoints only when a single binary relation exists.
def triples(v, pattern):
    for m in pattern.finditer(v.text):
        i, j = m.span()
        if i == 0 or j == len(v.text) or v.clause[i - 1] != v.clause[j]:
            continue
        lo, hi = i - 1, j
        while lo and i - lo < 41 and v.clause[lo - 1] == v.clause[i]:
            lo -= 1
        while hi - j < 41 and hi + 1 < len(v.text) and v.clause[hi + 1] == v.clause[j]:
            hi += 1
        if hi - lo > 40:
            continue
        left, right = v.text[lo:i], v.text[j : hi + 1]
        if min(len(left), len(right)) >= 2:
            yield left, m[0], right, lo, hi + 1


def directed(v):
    for left, verb, right, i, j in triples(v, PRED):
        role = KINDS[verb]
        if role in {"forward", "back"}:
            yield ((left, right) if role == "forward" else (right, left)), i, j


def direct_conflict(a, b):
    # Whole endpoints distinguish a shared suffix ("增长") from evidence
    # supporting the complete assertion.
    arrows = {pair: (i, j) for pair, i, j in directed(a)}
    for pair, _, _ in directed(b):
        if pair not in arrows and pair[::-1] in arrows:
            i, j = arrows[pair[::-1]]
            yield Edge("backwards", "C", i, j, 6)
    # An explicit actor of another action taking over the same verb+object.
    frames = list(triples(a, REL))
    actors = Counter(row[0] for row in frames)
    for person, verb, obj, _, _ in triples(b, REL):
        if (
            not PERSON.fullmatch(person)
            or actors[person] != 1
            or a.text.count(person) != 1
            or a.text.count(verb + obj) != 1
            or a.text.count(verb) != 1
        ):
            continue
        for who, action, what, i, j in frames:
            if (
                verb == action
                and obj == what
                and PERSON.fullmatch(who)
                and person != who
                and not re.search("与|和|由|被|向|给|为|及|对", person + who)
            ):
                yield Edge("inversion", "T", i, j, len(verb + obj))


def checked(source, claim, *, strict=False):
    old = candidate.previous(source, claim, strict=strict)
    if old.action == "withhold" or not source or not claim or len(source) > 600 or len(claim) > 800:
        return old
    # A complete quoted sentence is sufficient local support for this new
    # layer. Prior numeric, revision and contradiction checks retain priority.
    quote = claim.strip().rstrip("。！？!?；;")
    if not quote or any(quote == s.strip() for s in BOUNDARY.split(source)):
        return old
    a, b = view(source), view(claim)
    for edge in direct_conflict(a, b):
        return candidate.RelationChoice(
            candidate.ISSUES[edge.kind],
            edge.span(a),
            "withhold",
            old.mode,
            "semantic",
            old.attempts + ("semantic",),
        )
    result = candidate.choose(source, claim, strict=strict)
    if result.check != "semantic" or result.span is None:
        return result
    lo, hi = result.span
    # A period in another sentence cannot qualify this statistic.
    if result.issue == "semantic_scope" and BOUNDARY.search(source[lo:hi]):
        return old
    if result.issue == "semantic_cause":
        supported = {pair for pair, i, j in directed(a)}
        pairs = [pair for pair, i, j in directed(b)]
        if pairs and all(pair in supported for pair in pairs):
            return old
    return result
