"""Local evidence removal tests for the owner and the meaning of a connection.

A support score is not a calibrated probability. The product can use a
contrast only when the indicated source positions can be shown. Input text,
speaker names, and raw counts never enter the fitted coefficient table.
"""

import re
from collections import Counter
from dataclasses import dataclass
from math import exp, fsum, log

from meeting_agent.studio import assertion_paths as words
from meeting_agent.studio import (
    claim_chain,
    claim_sequence,
    event_links,
    predicate_review,
    proposition,
    support_alignment,
    support_policy,
)
from meeting_agent.studio import participant_evidence as roles

CARD = re.compile(r"^([^(]{1,32})\(([^()]{2,32})\)$")
INTRO = re.compile(
    r"^(?P<group>(?:发言人|参会者|提问(?:者)?|答复人)[a-z](?:\([^()]{2,32}\))?"
    r"(?:(?:和|与|及|、)(?:(?:发言人|参会者|提问(?:者)?|答复人))?[a-z](?:\([^()]{2,32}\))?){0,7})"
    r"(?:分别|一致|共同|都|则|主要|均|也)?(?P<what>"
    + support_alignment.PREFIX.pattern
    + r"|关注|追问|回应|提出疑问|解释|谈及|谈到|总结|分享|讨论|建议|:)"
)
SPEAK = re.compile(
    r"^(?:关注|询问|提问|追问|问|质疑|提出疑问)|(?:情况|事宜|方向|计划|进度|影响)的问题"
)
OBJECTIVE = re.compile(
    event_links.INLINE.pattern
    + "|以达到|旨在促成|进而|以实现|从而|以提升|动因是|以推动|以降低|以提高|希望借此|用于|意图|为的是|以求|以获得|以改善|以满足|以支持|以促进|以增强"
)
INSTRUMENT = re.compile(event_links.MEANS.pattern + r"|依托|靠着|借着|在于|根据|基于")
EFFECT = re.compile(
    r"提高|提升|推动|促进|拉动|带动|降低|减少|增加|保证|加强|维持|维系|带来|使得|促成|改善|增强|实现|确保|扩大|解决|保障|开拓|获得"
)
SHIFT = re.compile(r"(?:^|,)(?:此外|另外|另一方面|同时|此外还有|还有|再说|接下来)|[。;]")
LINKS = re.compile(
    r"(?:因为|由于|导致|缘于|得益于|所以|因此|才能|意味着|以便|为此|有利于|有助于|通过|推动|使得|提升了|提高了|降低了|促进了|帮助|带来|目的是|希望|为了|借此|从而|据此|目标|提升|促成|进而)"
)
SIGNALS = ("conditional", "tentative", "denied", "completed", "plan", "decision", "duty")
MULTIPLE = re.compile("各方|共同|分别|都表示|均表示")
LEAD = re.compile(
    r"^(?:公司|目前|位于|同时|企业|我们|主要|提出|此外|另外|通过|将会|可能|已经|还将|希望|预计|借助|利用|凭借|依靠|从而|为了|因此|未来|表示|认为|其中|随着)+"
)
MAX_NODES = 80
MAX_ATOMS = 28


@dataclass(frozen=True)
class Atom:
    value: str
    names: tuple[str, ...]
    question: bool
    block: int
    cause: int = -1


@dataclass(frozen=True)
class Reading:
    features: dict
    family: str
    evidence: list


def alias(raw):
    item = roles.norm(raw or "").strip()
    match = CARD.fullmatch(item)
    if not match:
        return item, ""
    return match[1].strip(), match[2].strip()


def speak(match):
    return expand(match["group"])


def expand(group):
    kind = re.match(r"[^a-z]+", group)[0]
    return tuple(
        (part if len(part) > 1 else kind + part)
        for part in re.split("[和与及、]", re.sub(r"\([^()]*\)", "", group))
    )


def atoms(text):
    """An explicit second speaker starts a new block, even after a comma."""
    block = 0
    raw = []
    for sentence in claim_sequence.SPLIT.findall(roles.norm(text)):
        block += 1
        names = ()
        asking = sentence.rstrip().endswith("?")
        last = means = -1
        for part in sentence.strip("。!?;").split(","):
            if not part:
                continue
            m = INTRO.match(part)
            if m:
                names = speak(m)
                asking = sentence.rstrip().endswith("?") or bool(
                    SPEAK.search(m["what"] + part[m.end() :]) or "询问" in part
                )
                part = part[m.end() :].lstrip(":")
                last = means = -1
                block += 1
            if not part:
                continue
            marker = INSTRUMENT.search(part)
            cuts = [m for m in OBJECTIVE.finditer(part) if len(part) - m.end() >= 2]
            if marker:
                effect = EFFECT.search(part, marker.end() + 3)
                if effect and not any(abs(v.start() - effect.start()) < 2 for v in cuts):
                    cuts.append(effect)
            origin = -1
            start = 0
            if (marker and marker.start() < 4) or (means >= 0 and SHIFT.match(part)):
                means = -1
            if means >= 0 and EFFECT.match(part):
                origin = means
            for cut in sorted(cuts, key=lambda x: x.start()):
                head = words.words(part[start : cut.start()])
                if len(LEAD.sub("", head)) >= 3:
                    raw.append(Atom(head, names, asking, block, origin))
                    last = len(raw) - 1
                start = cut.start()
                origin = last
            value = words.words(part[start:])
            if len(value) >= 2:
                raw.append(Atom(value, names, asking, block, origin))
                last = len(raw) - 1
                if marker and not cuts:
                    means = last
                elif origin >= 0:
                    means = -1
            if len(raw) > MAX_ATOMS:
                return []
    return raw


def score(q, nodes, counts):
    """Mix ordered coverage and rare local phrases; identical sentences stay tied."""
    line = LEAD.sub("", q.value)
    if len(line) < 4:
        line = q.value
    pairs = claim_sequence.features(line)
    weights = {k: 1 / (1 + log(1 + counts[k])) for k in pairs}
    total = fsum(weights.values()) or 1
    matches = []
    for s in nodes:
        shared = pairs & s.pairs
        fraction = fsum(weights[t] for t in shared) / total
        if not shared and pairs and len(line) > 8:
            matches.append(0.0)
            continue
        ordered = support_alignment.subsequence(line, s.mask)
        matches.append((0.60 * fraction + 0.40 * ordered) if pairs else ordered * 0.72)
    return matches


def closest(value, nodes):
    return max(range(len(nodes)), key=lambda k: (value[k], nodes[k].cited, -k))


def point(local, n):
    item = proposition.Support(local[n.turn]["id"], n.start, n.end).public()
    item["cited"] = n.cited
    return item


def combine(group, nodes, scores):
    """Constrain a proposed cause and effect to a local supporting explanation."""
    before, after = group
    a, b = scores[before], scores[after]
    idx = [i for i, node in enumerate(nodes) if node.cited and not node.asking]
    if not idx:
        return {}, []
    lead = max(idx, key=a.__getitem__)
    tail = max(idx, key=b.__getitem__)
    p, q = nodes[lead], nodes[tail]
    sa, sb = a[lead], b[tail]
    max_all = (sa + sb) * 0.5
    together = forward = explained = same_speaker = 0.0
    by_turn = {}
    for k in idx:
        u = nodes[k]
        by_turn.setdefault(u.who, []).append(k)
        both = 0.5 * (a[k] + b[k])
        together = max(together, both)
        forward = max(forward, both)
        if LINKS.search(u.body):
            explained = max(explained, both)
        if k and (v := nodes[k - 1]).turn == u.turn and v.cited and not v.asking:
            adv = 0.5 * (a[k - 1] + b[k])
            forward = max(forward, adv)
            if LINKS.search(u.body):
                explained = max(explained, adv)
    for keys in by_turn.values():
        same_speaker = max(same_speaker, 0.5 * (max(a[k] for k in keys) + max(b[k] for k in keys)))
    features = {
        "strength": min(sa, sb),
        "gap": max_all - together,
        "debt": max_all - forward,
        "bridge": max_all - explained,
        "author": max_all - same_speaker,
        "distant": float(p.turn != q.turn or abs(p.position - q.position) > 1),
        "inverted": float(p.turn == q.turn and q.position < p.position),
        "cross": float(p.turn != q.turn),
        "shared": float(lead == tail),
        "unexplained": float(not LINKS.search(q.body)),
        "new": 1 - min(sa, sb),
        "novel_end": 1 - sb,
    }
    return features, [p, q]


def inspect(local, refs, text):
    if not predicate_review.bounded(local, refs, text):
        return None
    rows, stmt = support_policy.normalized(local, text)
    targets = atoms(stmt)
    if not targets:
        return None
    nodes = list(claim_chain.sentences(rows, refs))
    if not 1 <= len(nodes) <= MAX_NODES:
        return None
    refs_idx = [i for i, n in enumerate(nodes) if n.cited]
    if not refs_idx:
        return None
    counts = Counter(t for n in nodes for t in n.pairs)
    owners = [alias(n.who) for n in nodes]
    speakers = {p for p, _ in owners}
    company = {c for _, c in owners if len(c) >= 2}
    score_table = [score(q, nodes, counts) for q in targets]
    channels = {}
    preferred = {}

    def record(group, features, weight, anchors):
        for k, v in features.items():
            channels.setdefault(group + "_" + k, []).append(float(v))
        if group not in preferred or weight > preferred[group][0]:
            preferred[group] = weight, anchors

    for i, (atom, sim) in enumerate(zip(targets, score_table, strict=True)):
        best = max(refs_idx, key=sim.__getitem__)
        base = sim[best]
        node = nodes[best]
        rival = closest(sim, nodes)
        # Scores for the claim if we remove competition outside the
        # cited speaker, sentence, and utterance type independently.
        mass = [exp(8 * (t - base)) if t > 0.05 else 0.0 for t in sim]
        normal = fsum(mass[k] for k in refs_idx) or 1.0
        is_question = atom.question
        matched = [k for k in refs_idx if nodes[k].asking == is_question]
        stance = base - max((sim[k] for k in matched), default=0.0)
        elsewhere = max((sim[k] for k, n in enumerate(nodes) if not n.cited), default=0.0)
        scope = claim_sequence.tags(atom.value)
        missing = len(scope - node.scope)
        primary = {
            "peak": base,
            "unmatched": 1 - base,
            "spread": 1 - mass[best] / normal,
            "question": float(node.asking),
            "reported": float(is_question),
            "outside": max(0.0, elsewhere - base),
            "competitor": elsewhere,
            "signed": float(bool(atom.names)),
            "role": stance,
            "new_tags": min(1.0, missing / 4),
            "passive": float(bool(roles.ON_BEHALF.search(atom.value))),
            "length": min(len(atom.value) / 32, 1),
            "extra_voice": max(0, sim[rival] - base) * float(owners[rival][0] != owners[best][0]),
        }
        for feature in SIGNALS:
            primary["lost_" + feature] = float(feature in node.scope and feature not in scope)
            primary["added_" + feature] = float(feature not in node.scope and feature in scope)
        record("content", primary, max(stance, 1 - base, elsewhere - base), [node, nodes[rival]])
        names = set(atom.names)
        firms = {c for c in company if atom.value.startswith(c)}
        if names or len(firms) == 1:
            eligible = [
                j for j in refs_idx if (owners[j][0] in names if names else owners[j][1] in firms)
            ]
            mine = max(eligible, key=sim.__getitem__) if eligible else best
            loss = base - (sim[mine] if eligible else 0)
            v = {
                "drop": loss,
                "moved": 1 - fsum(mass[k] for k in eligible) / normal,
                "missing": float(bool(names - speakers)),
                "uncited": float(bool(names - {owners[k][0] for k in refs_idx})),
                "conflict": float(not eligible),
                "plural": float(len(names) > 1),
                "only_other": float(not eligible) * base,
                "self": sim[mine] if eligible else 0.0,
            }
            record("owner", v, loss + 0.25 * v["uncited"], [node, nodes[mine]])
        if 0 <= atom.cause < i and targets[atom.cause].block == atom.block:
            result, anchors = combine((atom.cause, i), nodes, score_table)
            if result:
                record(
                    "edge",
                    result,
                    max(result["debt"], result["bridge"] * 0.45, result["new"] * 0.36),
                    anchors,
                )
    indicators = {
        "parts": len(targets) / MAX_ATOMS,
        "nodes": len(nodes) / MAX_NODES,
        "authors": min(1.0, len({owners[t][0] for t in refs_idx}) / 5),
        "coverage": len(refs_idx) / len(nodes),
        "multi": float(bool(MULTIPLE.search(stmt))),
        "relation": float("edge" in preferred),
        "voice": float("owner" in preferred),
        "amount": float(bool(claim_sequence.COUNT.search(stmt))),
        "assertive": float(bool(INSTRUMENT.search(stmt) or OBJECTIVE.search(stmt))),
    }
    for key, values in channels.items():
        indicators["max_" + key] = max(values)
        indicators["avg_" + key] = fsum(values) / len(values)
    family, (_, anchors) = max(preferred.items(), key=lambda v: v[1][0])
    points = []
    for n in anchors:
        p = point(local, n)
        if p not in points:
            points.append(p)
    measurements = {k: round(v, 5) for k, v in indicators.items() if round(v, 5)}
    return Reading(measurements, family, points)
