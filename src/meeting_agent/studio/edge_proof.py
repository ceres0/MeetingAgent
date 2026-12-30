"""Counterfactual checks of a proposed connection against local sentences.

If independent support collapses under the constraint that the two ends must
occur together, require a bridge near the proposed outcome. Keep the original
offsets. Neither a high word match nor a lack of conjunctions is sufficient.
"""

import re

from meeting_agent.studio import (
    claim_chain,
    claim_sequence,
    event_links,
    proposition,
    support_policy,
)
from meeting_agent.studio import (
    participant_evidence as author,
)
from meeting_agent.studio.owner_proof import LINE, START

# Match an introduced relation by deletion, not by the similarity of the new verb.
GAP = re.compile(
    r"[，,；;]\s*(?:(?:这样)?(?:会|可|能|将)?(?:促使|推动|导致|引发|带来|有利于|有助于|从而|因而|因此|所以|造成|使得|意味着|旨在|以此|借此|为了|目的(?:是|在于)|进而|用来|意图|以便|意在|用以|以满足|以实现|以解决|为的是)){1,2}(?:来|促成|实现|推动|促进|使|让|带来|了)?"
)
BRIDGE = re.compile(
    r"为此|为了|因为|出于|目的|意味着|由于|旨在|故而|因而|所以|因此|故此|之所以|原因|导致|要解决|以此|从而|缘于|意图|有利于|造成|有助于"
)


def original_line(local, refs, needle):
    if len(needle) < 7:
        return None
    found = []
    for row in local:
        if row["id"] not in refs:
            continue
        for m in LINE.finditer(row["text"]):
            if m[0].strip() == needle:
                found.append((row, m))
    return found[0] if len(found) == 1 else None


def minimal_pair(local, refs, text):
    if len(refs) < 2 or len(text) > 640:
        return None
    for split_at in GAP.finditer(text):
        left = text[: split_at.start()].strip()
        right = text[split_at.end() :].strip().rstrip("。!?！？")
        if not left or not right:
            continue
        a = original_line(local, refs, left)
        if not a:
            continue
        b = original_line(local, refs, right)
        if not b or a[0]["id"] == b[0]["id"]:
            continue
        if any(
            author.norm(text).strip("。") in author.norm(r["text"])
            for r in local
            if r["id"] in refs
        ):
            continue
        if any(
            c in text
            for c in ("？", "?", "「", "“", "假设", "据说", "可能是", "未必", "并非", "并不")
        ):
            continue
        if BRIDGE.match(right) or BRIDGE.search(
            b[0]["text"][max(0, b[1].start() - 18) : b[1].start()]
        ):
            continue
        return [proposition.Support(t["id"], m.start(), m.end()).public() for t, m in (a, b)]
    return None


NEXT = re.compile(
    event_links.INLINE.pattern
    + r"|旨在促成|以(?:应对|求|解决|换取|争取|防止|保障|确保|推动|缓解|弥补|满足)"
)


def sides(raw):
    flat = author.norm(raw)
    for end in re.finditer(r"[^;。!?]+", flat):
        text = end[0]
        voice = START.match(text)
        if voice:
            text = text[voice.end() :].strip(",")
        left = ""
        for part in text.split(","):
            for m in NEXT.finditer(part):
                a = part[: m.start()].rstrip()
                if len(a) < 4:
                    a = left
                b = part[m.end() :]
                a = event_links.NEUTRAL.sub("", a)
                if len(a) >= 4 and len(b) >= 4:
                    yield voice[1] if voice else "", a[-24:], b[:24], m[0]
            if len(part) >= 4:
                left = part


PROVIDES = re.compile(
    event_links.CONNECT.pattern
    + "|推动|围绕|依托|基于|提升|设立|驱动|旨在|解决|以此|从而|结合|这样|促进|以便|借助|使|意向|借此|有利于|借力|才能|使得|从而"
)
EXPLAIN = re.compile(
    event_links.CONNECT.pattern
    + "|推动|提升|这样|促进|使|关系|解决|有利|得以|依靠|功能|有助于|应用于|概念"
)


def association(local, refs, text):
    if len(text) > 420 or re.search(
        "如果|也许|不见得|未必|是否|也可能|不一定|疑似|假设|[?？]", text
    ):
        return None
    rows, stmt = support_policy.normalized(local, text)
    links = list(sides(stmt))
    if not links or len(links) > 6:
        return None
    nodes = [v for v in claim_chain.sentences(rows, refs) if v.cited and not v.asking]
    if not 2 <= len(nodes) <= claim_chain.MAX_NODES:
        return None
    for speaker, a, b, cue in links:
        candidates = [v for v in nodes if not speaker or v.who == speaker]
        if len(candidates) < 2:
            continue
        pa, pb = claim_sequence.features(a), claim_sequence.features(b)
        if min(len(pa), len(pb)) < 3:
            continue
        values = [
            (claim_chain.similarity(a, node, pa), claim_chain.similarity(b, node, pb), node)
            for node in candidates
        ]
        m, _, left = max(values, key=lambda v: v[0])
        _, n, right = max(values, key=lambda v: v[1])
        if m < 0.35 or n < 0.35 or left == right or a in right.body or b in left.body:
            continue
        if min(len(pa & left.pairs), len(pb & right.pairs)) < 3:
            continue
        spread = m + n - max(x + y for x, y, _ in values)
        if spread < 0.28:
            continue

        # Falsify the split reading. Does either endpoint fit a neighbour
        # of the other one? If so, keep the original treatment.
        def near(t, u):
            return t.turn == u.turn and abs(t.position - u.position) <= 1

        if near(left, right):
            continue
        by_target = [(x, u) for x, _, u in values if near(u, right)]
        rival = max(x for x, _ in by_target) + max(y for _, y, u in values if near(u, left))
        if m + n - rival < 0.5:
            continue
        if any(cue in u.body and len(pb & u.pairs) >= 2 for _, u in by_target):
            continue
        # Preserve a compatible forward link. A result recorded as a
        # premise of a different process is not a license for a new goal.
        reverse = left.turn == right.turn and left.position > right.position
        if not PROVIDES.search(left.body) or (not reverse and EXPLAIN.search(right.body)):
            continue
        return [
            proposition.Support(local[u.turn]["id"], u.start, u.end).public() for u in (left, right)
        ]
    return None
