"""Ask which minimal evidence units support a claim and which force a topic change.

Estimate the support lost under four restrictions: the attributed participant,
assertive rather than interrogative evidence, one conversation topic, and a
common local predicate for an action and its result. An external match may
invalidate a claim of support but can never become a new positive citation.
"""

import re
from collections import Counter
from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import (
    byline_check,
    claim_sequence,
    predicate_review,
    proposition,
    support_policy,
    support_probe,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    support_alignment as ordered,
)

# Windows reset at a sentence boundary or a new numbered argument.
PLURAL = re.compile(
    r"^(?:发言人|发言方|参会者|提问)[a-z](?:[、和与及](?:发言人|参会者|提问)?[a-z](?![a-z]))+"
)
SENTENCE = re.compile(r"[^。!?！？;；\n]+[。!?！？;；]?")
CUT = re.compile(r"(?:[^,，]|(?<=\d),(?=\d{3}(?:[^0-9]|$)))+")
OPEN = re.compile(
    r"^(?:此外|另外|另一方面|另一个|还要|对于|而对于|再者|(?:第?[一二三四五六七八九])(?:是|[、:,]))"
)
BOUNDARY = re.compile(r"^(?:同时|此外|另外|另一方面|各自|分别|其次|另一)")
SIGN = re.compile(r"(?:发言人|发言方|提问|参会者)[a-z](?![a-z])")
STATUS = re.compile(r"尚未|未能|不确定|待定|未明确|暂未|尚在|未在|不能确定|没有给出|不清楚")
VOLITION = re.compile(
    "意图|旨在|出于|旨以|从而|目的|以便|希望借此|目标|以此|进而|为了|用来|用于|为的是|以实现|以提升|以促进|以降低|以支持|以提高|以推动|以达到|以减少|以优化|以建立"
)
RESULT = re.compile(
    r"^(?:并|同时|有望|正在|来|以|持续|进一步|共同|有效|有助于|可以|更好地|能|从而|有利于)*(?:使|改善|提升|提高|优化|扩大|降低|缩短|增加|增强|避免|控制|巩固|推动|减少|形成|起到|刺激|保障|支持|实现|强化|加速|满足|创造|维持|应对|解决|带动|助力|促进|引发|造成)"
)
PRED = re.compile(
    "可?用于|可?应用于|主要包括|负责|归属|适用|面向|依赖|涉及|涵盖|来自|推出|开发|生产|签署|客户|提出|认为|采取|承担|承接"
)
REPORT = re.compile("提问|询问|追问|请问|问及|提及|谈到|表示|回应|称|介绍|提出|指出|建议|关注")
QUERY = re.compile(r"^[^,]{0,8}(?:询问|关注|质疑|发问|提问(?![a-z])|希望了解|问及)|[?？]")
PERIOD = re.compile(
    r"20[1-3]\d年?|[前下今往上明本去当同]年|[第]?[一二三四1234]季度|[上下]半年|q[1234]"
)
CONTRAST = re.compile(r"相比|比上|较上|同比|环比|对比|上年同期|去年同期")
ATTACH = re.compile(
    "因而|引起|原因|是因为|是由于|得益于|由于|导致|所以|因而|带来|进而|表明|基于|从而|通过|为了|推动|用于|使得|希望|旨在|能够|才能|在于"
)
PROPOSED = re.compile("希望|计划|可能|目标|预计|考虑|拟|力争|争取|若|打算|有望")
EXACT = re.compile("确认|明确|已完成|保证|承诺|肯定|一定会|必将|已经|达成|决定|同意")
TOGETHER = re.compile(r"^(?:共同|各方|大家|与会方|一致|各家|双方)")
REPLACE = re.compile(
    r"^(?:同时|而且|另外|此外|代表|公司|本公司|项目|目前|主要|其中|此外|通过|为了|以便|并且|未来|通过|根据|利用|已经|当前|今年|我们|因此|随着|实施|包括|其余|并将|预计|以及|而是|这个|关于)+"
)
CAP = 112
MAX = 24


@dataclass(frozen=True)
class Unit:
    turn: int
    topic: int
    sequence: int
    group: int
    question: bool
    cited: bool
    who: str
    raw: str
    start: int
    end: int
    grams: frozenset
    index: dict


@dataclass(frozen=True)
class Query:
    group: int
    text: str
    raw: str
    named: str
    ask: bool
    effect: bool
    previous: int


@dataclass(frozen=True)
class Report:
    values: dict
    focus: str
    evidence: list


def turns(local, refs):
    topic = 0
    group = 0
    for k, row in enumerate(local):
        who = support_probe.alias(row.get("speaker"))[0]
        if not byline_check.answer(row):
            topic += 1
        step = 0
        for m in SENTENCE.finditer(row["text"]):
            line = roles.norm(m[0])
            asks = line.endswith("?") or bool(byline_check.ASKING.search(who))
            group += 1
            for unit in CUT.finditer(m[0]):
                x = roles.norm(unit[0])
                if OPEN.match(x):
                    group += 1
                body = paths.words(x)
                if len(body) < 2:
                    continue
                yield Unit(
                    k,
                    topic,
                    step,
                    group,
                    asks,
                    row["id"] in refs,
                    who,
                    body,
                    m.start() + unit.start(),
                    m.start() + unit.end(),
                    frozenset(claim_sequence.features(body)),
                    ordered.index(body),
                )
                step += 1


def queries(claim):
    result = []
    line = roles.norm(claim)
    for k, m in enumerate(SENTENCE.finditer(line)):
        text = m[0]
        speaker = ""
        prior = -1
        for component in CUT.finditer(text):
            raw = component[0].strip("。;!? ")
            plural = PLURAL.match(raw)
            named = plural or SIGN.match(raw)
            if named:
                speaker = "" if plural else named[0]
                prior = -1
                raw = ordered.PREFIX.sub("", raw[named.end() :]).lstrip(":")
            if BOUNDARY.match(raw):
                prior = -1
            pieces = re.split(
                r"、|(?<!所)(?=旨在|为了|从而|以便|以实现|以推动|以提升|以提高|意图|以满足|以降低|以支持|进而|并通过)",
                raw,
            )
            for v in pieces:
                body = REPLACE.sub("", paths.words(v))
                if len(body) < 3:
                    body = paths.words(v)
                if len(body) < 3:
                    continue
                edge = bool(RESULT.match(v) or VOLITION.match(v))
                result.append(Query(k, body, v, speaker, bool(QUERY.search(text)), edge, prior))
                if len(result) > MAX:
                    return []
                prior = len(result) - 1
    return result


def affinities(q, spans, counts):
    keys = claim_sequence.features(q.text)
    weights = {k: 1 / (1 + counts[k]) for k in keys}
    total = fsum(weights.values()) or 1.0
    out = []
    for u in spans:
        shared = keys & u.grams
        if not shared and len(keys) > 2:
            out.append(0.0)
        else:
            local = fsum(weights[k] for k in shared) / total
            cover = ordered.subsequence(q.text, u.index)
            out.append(min(1.0, 0.58 * local + 0.42 * cover))
    return out


def point(local, v):
    entry = proposition.Support(local[v.turn]["id"], v.start, v.end).public()
    entry["cited"] = v.cited
    return entry


def best(indices, values):
    return max((values[i] for i in indices), default=0.0)


def resolve(name, roster):
    """Treat the two generic speaker prefixes as aliases only for an unambiguous roster."""
    if not name or name in roster or not re.fullmatch("发言[人方][a-z]", name):
        return name
    alternate = ("发言方" if name.startswith("发言人") else "发言人") + name[-1]
    return alternate if alternate in roster else name


def match(local, refs, claim):
    if not predicate_review.bounded(local, refs, claim):
        return None
    rows, stmt = support_policy.normalized(local, claim)
    used = queries(stmt)
    if not used:
        return None
    spans = list(turns(rows, refs))
    if not 1 <= len(spans) <= CAP:
        return None
    inside = [i for i, v in enumerate(spans) if v.cited]
    if not inside:
        return None
    counts = Counter(word for v in spans for word in v.grams)
    values = [affinities(q, spans, counts) for q in used]
    chosen = [max(inside, key=t.__getitem__) for t in values]
    scores = {}
    candidates = []

    def observe(key, v):
        scores.setdefault(key, []).append(max(0.0, min(1.0, v)))

    authors = {spans[i].who for i in inside}
    roster = {v.who for v in spans}
    for i, q in enumerate(used):
        k = chosen[i]
        v = spans[k]
        a = values[i]
        peak = a[k]
        other = max(range(len(spans)), key=lambda z: (a[z], int(spans[z].cited)))
        asking = v.question and not q.ask
        declarative = best([j for j in inside if not spans[j].question], a)
        question = peak - declarative if asking else 0.0
        speaker = resolve(q.named, roster)
        named = (
            peak - best([j for j in inside if spans[j].who == speaker], a)
            if q.named and not q.ask
            else 0.0
        )
        loose = a[other] - peak
        missing = 1 - peak
        observe("unsupported", missing)
        observe("speaker", named)
        observe("aside", loose)
        observe("ask", question)
        observe("stance", float(bool(PROPOSED.search(v.raw)) and not PROPOSED.search(q.raw)))
        observe("extra", float(bool(EXACT.search(q.raw)) and not EXACT.search(v.raw)))
        observe("relative", float(bool(CONTRAST.search(q.raw)) != bool(CONTRAST.search(v.raw))))
        observe("subject", float(bool(PRED.search(q.raw))) * missing)
        observe("orphan", missing * float(q.effect))
        observe("weak_goal", missing * float(bool(VOLITION.search(q.raw))))
        observe("missing_link", float(bool(ATTACH.search(q.raw)) and not ATTACH.search(v.raw)))
        observe("detail", min(len(q.text) / 16, 1))
        observe("uncited_predicate", loose * float(bool(PRED.search(q.raw))))
        observe("new_time", float(bool(set(PERIOD.findall(q.raw)) - set(PERIOD.findall(v.raw)))))
        if speaker and speaker not in authors:
            observe("absent", 1.0)
        if len(q.text) >= 4:
            for sub in (q.text[:4], q.text[-4:]):
                observe("lost_phrase", float(sub not in v.raw))
        if max(question, named, loose) > 0.05:
            tag = (
                "voice"
                if named > max(question, loose)
                else "prompt"
                if question >= loose
                else "outside"
            )
            candidates.append((max(question, named, loose), tag, [v, spans[other]]))
        if q.previous < 0:
            continue
        j = q.previous
        prev = used[j]
        b = values[j]
        anchor = spans[chosen[j]]
        high = b[chosen[j]]
        together = max(a[h] + b[h] for h in inside)
        # Best orientation-constrained pair in the same sentence, at most
        # two intervening clauses on either side. No unrestricted Cartesian join.
        combined = auth = event = 0.0
        for h in inside:
            left = spans[h]
            cost = b[h]
            if cost + peak <= combined:
                continue
            for z in range(h, min(h + 4, len(spans))):
                right = spans[z]
                if left.group != right.group or left.turn != right.turn:
                    break
                combined = max(combined, cost + a[z])
        for t in {spans[h].turn for h in inside}:
            same = [h for h in inside if spans[h].turn == t]
            auth = max(auth, best(same, a) + best(same, b))
        for t in {spans[h].topic for h in inside}:
            same = [h for h in inside if spans[h].topic == t]
            event = max(event, best(same, a) + best(same, b))
        floor = min(peak, high)
        joint = (peak + high - combined) * 0.5
        split = (peak + high - auth) * 0.5
        different = (peak + high - event) * 0.5
        arrow = q.effect or bool(ATTACH.search(q.raw + prev.raw))
        observe("pair_gap", peak + high - together)
        observe("block_debt", joint)
        observe("turn_debt", split)
        observe("topic_debt", different)
        observe("voice_switch", floor * float(v.who != anchor.who))
        observe("reverse", floor * float(v.turn == anchor.turn and v.sequence < anchor.sequence))
        observe("event_gap", floor * float(arrow and v.group != anchor.group))
        observe("operator", float(bool(q.effect)))
        observe("arrow_cost", float(arrow) * joint)
        observe("cross_effect", float(q.effect) * different)
        observe("cross_topic", float(v.topic != anchor.topic))
        observe(
            "distance",
            min(1.0, abs(v.sequence - anchor.sequence) / 6) if v.turn == anchor.turn else 1.0,
        )
        observe(
            "cross_time",
            float(
                arrow
                and bool(PERIOD.search(v.raw))
                and bool(PERIOD.search(anchor.raw))
                and set(PERIOD.findall(v.raw)).isdisjoint(PERIOD.findall(anchor.raw))
            ),
        )
        observe("grounded_pair", floor)
        if max(split, different) > 0.075 or arrow and (joint > 0.11 or missing > 0.45):
            tag = "edge" if arrow else "topic"
            candidates.append(
                (max(joint, different * 1.5, missing * 0.47 if arrow else 0.0), tag, [anchor, v])
            )
    line = roles.norm(stmt)
    data = dict(
        plural=float(any(PLURAL.match(v) for v in re.split("[,;。]", line))),
        quoted=float(bool(byline_check.QUOTED.search(stmt) or "“" in stmt)),
        refs=len(refs) / 5,
        authors=min(1.0, len(authors) / 5),
        atoms=len(used) / MAX,
        involved=min(1.0, len({spans[i].turn for i in chosen}) / 5),
        topics=min(1.0, len({spans[i].topic for i in chosen}) / 5),
        counts=float(bool(claim_sequence.COUNT.search(stmt))),
        assigned=float(bool(SIGN.search(line))),
        ongoing=float(bool(STATUS.search(stmt))),
        collective=float(bool(TOGETHER.search(stmt))),
        named=float(bool(REPORT.search(stmt))),
        intent=float(bool(VOLITION.search(stmt))),
        relation=float(bool(ATTACH.search(stmt))),
        committed=float(bool(EXACT.search(stmt))),
        question_alone=float(all(spans[i].question for i in inside)),
        all_cited=float(len(set(refs)) == len({rows[spans[i].turn]["id"] for i in chosen})),
    )
    for k, vs in scores.items():
        data["max_" + k] = max(vs)
        data["avg_" + k] = fsum(vs) / len(vs)
    if candidates:
        power, focus, points = max(candidates, key=lambda v: v[0])
    else:
        power = 0.0
        focus = "item"
        points = [spans[chosen[min(range(len(used)), key=lambda j: values[j][chosen[j]])]]]
    data["power"] = min(power, 1.0)
    evidence = [point(local, points[0])]
    if len(points) > 1 and points[0] is not points[1]:
        evidence.append(point(local, points[1]))
    return Report({k: round(v, 6) for k, v in data.items()}, focus, evidence)
