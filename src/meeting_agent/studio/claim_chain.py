"""Compare independent clause matches to a consistent path through cited speech.

Each candidate node is a real sentence. Measure how much apparent support is
lost when adjacent statements must keep their attributed voice and when a goal
or consequence must have a local bridge. A score is not an entailment proof.
"""

import re
from dataclasses import dataclass
from itertools import pairwise

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    claim_sequence as seq,
)
from meeting_agent.studio import (
    clause_trace as cues,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    proposition,
    support_policy,
)
from meeting_agent.studio import (
    support_alignment as align,
)

SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]*")
MAX_NODES = 80
MAX_LINKS = 8
CONNECT = re.compile(
    "|".join(
        "(?:" + p.pattern + ")" for p in (cues.MEDIUM, cues.CONCEPT, cues.CHANGE, align.RELATION)
    )
)
CONTEXT = ("plan", "denied", "conditional", "tentative", "decision", "duty", "completed")


@dataclass(frozen=True)
class Sentence:
    turn: int
    position: int
    who: str
    cited: bool
    asking: bool
    roles: frozenset
    scope: frozenset
    bridge: bool
    body: str
    mask: dict
    pairs: set
    start: int
    end: int


@dataclass(frozen=True)
class Part:
    body: str
    sentence: int
    names: frozenset
    agents: frozenset
    scope: frozenset
    link: bool
    reported: bool


def sentences(local, refs):
    for k, t in enumerate(local):
        who = roles.norm(t.get("speaker") or "").strip()
        for j, m in enumerate(SENTENCE.finditer(t["text"])):
            full = roles.norm(m[0])
            body = paths.words(full)
            if body:
                yield Sentence(
                    k,
                    j,
                    who,
                    t["id"] in refs,
                    proposition.is_question({"text": full, "speaker": who}),
                    seq.participants(body),
                    seq.tags(full),
                    bool(CONNECT.search(full)),
                    body,
                    align.index(body),
                    seq.features(full),
                    m.start(),
                    m.end(),
                )


def pieces(text):
    for j, block in enumerate(seq.SPLIT.findall(roles.norm(text))):
        names = frozenset()
        agents = frozenset()
        for part in block.split(","):
            if not part:
                continue
            mentioned = list(seq.NAMED.finditer(part))
            if mentioned and mentioned[0].start() <= 4:
                names = frozenset(m[0] for m in mentioned)
                agents = frozenset()
                part = align.PREFIX.sub("", seq.NAMED.sub("", part), count=1)
            # Do not use a relationship word alone as support for both endpoints.
            start = 0
            for stop in [
                *(
                    m.start()
                    for m in CONNECT.finditer(part)
                    if m.start() >= 4 and len(part) - m.end() >= 3
                ),
                len(part),
            ]:
                if stop - start < 4 and stop < len(part):
                    continue
                unit = part[start:stop]
                start = stop
                body = paths.words(unit)
                if len(body) < 2:
                    continue
                explicit = seq.participants(body)
                if explicit:
                    agents = explicit
                yield Part(
                    body,
                    j,
                    names,
                    agents,
                    seq.tags(unit),
                    bool(CONNECT.search(unit)),
                    bool(cues.AS_REPORT.search(unit)),
                )


def similarity(query, source, pairs):
    ordered = align.subsequence(query, source.mask)
    return (0.56 * ordered + 0.44 * seq.cover(pairs, source.pairs)) if pairs else ordered


def features(query, nodes, scores):
    ordered = sorted((i for i, s in enumerate(nodes) if s.cited), key=lambda i: -scores[i])
    location = ordered[0]
    s = nodes[location]
    high = scores[location]

    def best(ok, indices=ordered):
        return max((scores[i] for i in indices if ok(nodes[i])), default=0.0)

    speaker = best(lambda r: not query.names or r.who in query.names)
    stand = best(lambda r: r.asking == query.reported)
    role = best(lambda r: not query.agents or bool(r.roles & query.agents))
    adjacent = best(lambda r: r.turn == s.turn and r.position != s.position)
    outer = best(lambda r: not r.cited, range(len(nodes)))
    # Use the alternative reading only to measure the gap. Never return it as positive proof.
    focus = best(
        lambda r: (
            (not query.names or r.who in query.names)
            and (not query.agents or bool(r.roles & query.agents))
            and (not r.asking or query.reported)
            and (not query.link or r.bridge)
        )
    )
    q = query.body
    k = max(1, min(len(q) // 2, 5))
    head = q[:k]
    tail = q[-k:]
    a = align.subsequence(head, s.mask)
    b = align.subsequence(tail, s.mask)
    common = {
        "similarity": high,
        "other_sentence": adjacent,
        "outside": max(0.0, outer - high),
        "asking": s.asking,
        "asks": query.reported,
        "only_ask": high - stand,
        "same_voice": speaker,
        "voice_cost": high - speaker,
        "role_cost": high - role,
        "focus": focus,
        "loss": high - focus,
        "link": query.link,
        "name": bool(query.names),
        "agent": bool(query.agents),
        "head": a,
        "tail": b,
        "tail_only": max(b - a, 0.0),
        "head_only": max(a - b, 0.0),
        "unique": high - max((scores[i] for i in ordered[1:]), default=0.0),
        "token_copy": q in s.body,
        "moved_name": query.names and s.who not in query.names or False,
        "edge_lost": query.link and not s.bridge,
        "edge_cost": high - best(lambda r: r.bridge) if query.link else 0.0,
        "suffix": max(
            (j + 1 for j in range(min(6, len(q))) if q[len(q) - j - 1 :] in s.body), default=0
        )
        / 6,
    }
    for name in CONTEXT:
        common["added_" + name] = name in query.scope and name not in s.scope
        common["missed_" + name] = name in s.scope and name not in query.scope
    return common, ordered[:MAX_LINKS]


def joint(a, b, one, two):
    if a.sentence != b.sentence or (b.names and b.names != a.names):
        return 0.0, 0.0
    voice = one.who != two.who or (not one.who and one.turn != two.turn)
    if one.turn == two.turn:
        gap = abs(one.position - two.position)
        distance = min(gap * 0.045, 0.19) + 0.045 * (two.position < one.position)
    else:
        distance = 0.29 if voice else 0.16
    link = 0.0
    if a.link or b.link:
        if one.turn != two.turn or abs(one.position - two.position) > 1:
            link = 0.35
        elif not (one.bridge or two.bridge):
            link = 0.23
        elif one.position != two.position:
            link = 0.055
    return distance, link


def measure(local, refs, text):
    rows, statement = support_policy.normalized(local, text)
    nodes = list(sentences(rows, refs))
    wanted = list(pieces(statement))
    if (
        not wanted
        or len(wanted) > seq.MAX_PARTS
        or len(nodes) > MAX_NODES
        or not any(u.cited for u in nodes)
    ):
        return None
    values = []
    lattice = []
    scores = []
    for q in wanted:
        pairs = seq.features(q.body)
        cost = [similarity(q.body, s, pairs) for s in nodes]
        obs, indices = features(q, nodes, cost)
        scores.append(cost)
        lattice.append(indices)
        values.append(obs)
    # Viterbi with three transition costs. Keep a backpointer only for the joint path.
    pay = [{k: scores[0][k] for k in lattice[0]} for _ in range(3)]
    back = []
    for j, (a, b) in enumerate(pairwise(wanted), 1):
        next_pay = [{} for _ in pay]
        best = {}
        for k in lattice[j]:
            u = nodes[k]
            gains = [-float("inf")] * 3
            for last in lattice[j - 1]:
                v = nodes[last]
                x, y = joint(a, b, v, u)
                for z, charge in enumerate((x, y, x + y)):
                    val = pay[z][last] - charge
                    if val > gains[z]:
                        gains[z] = val
                        if z == 2:
                            best[k] = last
            for z, total in enumerate(gains):
                next_pay[z][k] = total + scores[j][k]
        back.append(best)
        pay = next_pay
    pos = [max(pay[-1], key=pay[-1].get)]
    for step in reversed(back):
        pos.append(step[pos[-1]])
    pos.reverse()
    path = [nodes[k] for k in pos]
    n = len(wanted)
    independent = sum(v["similarity"] for v in values)
    means = {}
    for name in values[0]:
        group = [v[name] for v in values]
        means["avg_" + name] = sum(group) / n
        means["max_" + name] = max(group)
        if name in ("similarity", "focus", "head", "tail", "same_voice"):
            means["min_" + name] = min(group)
    for which, t in zip(("voice", "bridge", "joint"), pay, strict=True):
        means[which + "_debt"] = max(0.0, (independent - max(t.values())) / n)
    means.update(
        parts=n / seq.MAX_PARTS,
        turns=len({u.turn for u in path}) / len(refs),
        switches=sum(a.who != b.who for a, b in pairwise(path)) / n,
        choice=sum(k != v[0] for k, v in zip(pos, lattice, strict=True)) / n,
        support=max(0.0, max(pay[2].values()) / n),
        whole=max(sum(r[i] for r in scores) / n for i, u in enumerate(nodes) if u.cited),
        other_voice=len({u.who for u in path}) / n,
        binding=sum(u.bridge and q.link for u, q in zip(path, wanted, strict=True)) / n,
    )
    # Sparsify after rounding so near-zero debt does not survive as a feature.
    vector = {"chain_" + k: round(float(z), 5) for k, z in means.items()}
    return {k: v for k, v in vector.items() if v}, path, values
