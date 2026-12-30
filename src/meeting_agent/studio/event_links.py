"""Look for a missing edge, not just two matching endpoints.

Each affirmative endpoint must have a concrete lexical anchor. Separate
turns, independent list items or displaced partners make a join suspect.
A plausible bridge in the citations defeats this check.
"""

import re
from itertools import pairwise

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    claim_edits,
)
from meeting_agent.studio import (
    clause_trace as cues,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    support_alignment as align,
)

INLINE = re.compile(
    r"是为了|旨在|目的是|为了|意在|以便|用来|用于|从而|有助于|带来|推动|促进|导致|引发|"
    r"致使|造成|加剧|促使|带动|使得|(?:降低|减少|提高|提升|缩短|改善)了|(?<!使|促|致)使(?!用)"
)
BEFORE = re.compile(r"^(?:为(?:了)?|旨在|以便)([^了，,。]{4,36})$")
MEANS = re.compile(r"通过|借助|利用|凭借|依靠")
SPLICE = re.compile(
    r"^(?:因此|因而|由此|为此|所以|故而|于是|从而|这(?:一|些)?(?:也|能)?(?:有利于|有助于|将|让|使|导致|带来)|这样|借此|进而|主要原因)"
)
CONNECT = re.compile(
    r"因为|由于|原因|因而|因此|由此|所以|才会|帮助|带来|目标|为了|借此|有效|得益于|从而|进而|有助于|使得|带动|用于|驱动|导致|旨在|以便|通过|针对|为此|目的"
)
PARALLEL = re.compile(r"(?:一是|二是|三是|其一|其二|另外|另一个|分别|与此同时|同时还有|独立)")
NEUTRAL = re.compile(
    r"^(?:(?:发言人|参会者)[a-z](?:表示|指出|介绍|提到|认为)|我们|公司|本月|由于|因为|通过|利用|为了|旨在|用于|是为了|从而|因此|第一项|第二项|一是|二是|三是|同时|所以|另外|已|将|会)+"
)
EXTRA = re.compile(
    r"否则|可能|预计|如果|是否|即使|假设|未必|据说|猜测|比如|例如|部分人|没有|并非|不是|并未|不一定|[?？「」“”]"
)
UNI = re.compile("也|还|已经|了|这次|这项|这项工作")
STOP = re.compile(r"^和|^以及|^(?:及|与|或)|(?:和|与|将|会|的|及|或|以及|并)$")


def terms(q):
    return paths.words(UNI.sub("", NEUTRAL.sub("", q)))


def claims(text):
    for sentence in re.split(r"[。!?;\n]", roles.norm(text)):
        parts = sentence.split(",")
        for a, b in pairwise(parts):
            if goal := BEFORE.match(a):
                yield b, goal[1], False
            if m := INLINE.match(b):
                yield a, b[m.end() :], False
            if (m := MEANS.search(a)) and cues.CHANGE.match(b):
                yield a[m.end() :], b, False
        for part in parts:
            for m in INLINE.finditer(part):
                if m.start() > 0:
                    yield part[: m.start()], part[m.end() :], False
            # An instrumental construction can omit the verb that joins
            # the means to the result. Infer a split only on exact phrases.
            if (m := MEANS.search(part)) and len(part) - m.end() <= 36:
                body = part[m.end() :]
                for k in range(4, len(body) - 3):
                    if not (STOP.search(body[:k]) or STOP.search(body[k:]) or "、" in body):
                        yield body[:k], body[k:], True


def present(target, s, exact=False):
    if len(target) < 3:
        return False
    if target in s:
        return True
    if exact:
        return False
    if len(target) < 5:
        return False
    pairs = set(paths.grams(target))
    coverage = len(pairs & set(paths.grams(s)))
    return (
        coverage >= max(2, len(pairs) * 0.52) and align.subsequence(target, align.index(s)) >= 0.75
    )


def separated(items, i, j):
    left, right = items[i], items[j]
    a, b = left.body, right.body
    if PARALLEL.search(a) and PARALLEL.search(b):
        return True
    lo, hi = sorted((i, j))
    if (
        SPLICE.search(a)
        or SPLICE.search(b)
        or BEFORE.search(a)
        or BEFORE.search(b)
        or any(SPLICE.search(row.body) for row in items[lo + 1 : hi + 1])
    ):
        return False

    def has_partner(s):
        cue = re.search(r"是为了|旨在|是为|目的是|意在|针对的是|针对了|用于|用来|以便", s)
        return bool(cue and len(terms(s[: cue.start()])) >= 3 and len(terms(s[cue.end() :])) >= 3)

    if left.ref == right.ref:
        # In one turn a simple list of facts does not license an edge,
        # but it also does not establish a *different* attachment.
        return has_partner(a) and has_partner(b)
    if (has_partner(a) or has_partner(b)) and not (INLINE.match(a) or INLINE.match(b)):
        return True
    return not any(CONNECT.search(s) or INLINE.search(s) or cues.CONCEPT.search(s) for s in (a, b))


def contrast(text, items):
    if not 2 <= len(items) <= 96 or len(text) > 300 or EXTRA.search(text):
        return None
    if not (INLINE.search(text) or MEANS.search(text) or "为" in text):
        return None
    for ref in {s.ref for s in items}:
        if paths.words(roles.norm(text)) in paths.words(
            "".join(s.body for s in items if s.ref == ref)
        ):
            return None
    if any(
        not s.asked
        and re.search(
            "前者.{0,14}后者|后者.{0,14}前者|(?:两者|二者|两项|二者之间|两件事).{0,15}(?:相互|确有|存在|相联|相关|关联|因果)|确实是因为|正是因为",
            s.body,
        )
        for s in items
    ):
        return None
    indexed = [terms(s.body) for s in items]
    for n, (first, second, exact) in enumerate(claims(text)):
        if n > 48:
            break
        a, b = terms(first), terms(second)
        if (
            min(len(a), len(b)) < 3
            or max(len(a), len(b)) > 44
            or len(a) + len(b) < 8
            or a in b
            or b in a
        ):
            continue
        left = [i for i, v in enumerate(indexed) if present(a, v, exact)]
        if not left:
            continue
        right = [j for j, v in enumerate(indexed) if present(b, v, exact)]
        if not right or set(left) & set(right):
            continue
        if len(left) * len(right) > 6:
            continue
        if any(items[k].asked or claim_edits.UNCERTAIN.search(items[k].body) for k in left + right):
            continue
        if any(not separated(items, i, j) for i in left for j in right):
            continue
        # Matching only fragments of an explicitly linked alternative in
        # another citation is not a sufficient reason to hide a statement.
        if any(
            INLINE.search(it.body) and present(a, s) and present(b, s)
            for it, s in zip(items, indexed, strict=True)
        ):
            continue
        return [items[left[0]].mark(), items[right[0]].mark()]
    return None
