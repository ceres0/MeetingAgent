"""Estimate whether one source can carry the participants and purpose of an assertion.

Retain the top local witness for each slot and compare it with the best witness
after applying a constraint. A good answer may have low lexical agreement:
none of the values below is a truth probability or a replacement citation.
"""

import re
from collections import Counter
from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    claim_chain,
    predicate_review,
    proposition,
    support_alignment,
    support_policy,
    support_probe,
    topic_alignment,
)
from meeting_agent.studio import (
    claim_sequence as seq,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)

SPLIT = re.compile(r"[。;!?\n]")
ATTRIBUTION = re.compile(
    r"^(?:发言人|参会者|发言方|提问)[a-z](?![a-z])(?:指出|认为|提出|称|谈到|介绍|表示|披露|说明|回应|强调|明确表示|建议|讲到|说|谈及|提到|主张|分享|解释)?[:;,]?"
)
JOIN = re.compile(r"(?:、|和|与|以及|及)")
PREDICATE = re.compile(
    r"共同|分别|需要|将|应当|认为|已经|执行|负责|承担|拥有|打算|针对|通过|安排|表示|要求|接受|能够|提出|提供|采取|考虑|强调|承诺|决定|计划|推出|开发|公布|可以|进行|被|由|会|拟|(?:在|对)(?!于)"
)
AMBIGUOUS = re.compile("所有|各方|各自|全体|双方|大家|一致|所有人|多数|普遍|均为")
ASSIGNMENT = re.compile("负责|承担|任命|交给|派遣|授权|签订|主管|分工|主导|履行|委托|主持|执行")
SPEECH = re.compile(
    r"(?:负责)?(?:介绍|说明|解释|回答|指出|提问|询问|发问|讨论|分析|梳理|阐述|讲解|交流)"
)
CAUSAL = re.compile(
    r"通过|凭借|借助|依靠|依托|利用|得益于|旨在|有助于|目的|意图|为了|带动|进而|从而|有利于|推动|能让|使得|促使|以便|导致|基于|促进|因此|实现"
)
MEANS = re.compile(r"通过|凭借|借助|依靠|依托|利用|采用|引入|依赖|依托于")
RESULT = re.compile(
    r"^(?:并且?|来|还|可以|能够|持续|帮助|将|实现|有望|从而|旨在|最终|以|以此|有助于|推动|进而|更好地|可|会){0,4}(?:使|解决|带动|改善|突破|带来|提高|提升|降低|加快|实现|扩大|推动|丰富|增强|减少|缩短|拓展|支持|满足|打通|节约|增加|保证|维持|确保|保持|形成|达成|培养|促进|优化|适应|达到|防止|控制|避免|争取|开拓|取得|帮助|便利|加强|巩固|带给|获得|应对|采用|建立)"
)
PURPOSE = re.compile(
    r"为了|旨在|以便|从而|意在|意图|试图|进而|有助于|目的是|用来|助力|以实现|以促进|以提升|以满足|以推动|以适应|以支持"
)
FUTURE = re.compile(
    r"将会|将于|计划|还将|预计|未来|今后|明年|下半年|打算|即将|有望|可能|有机会|拟|力争"
)
ALREADY = re.compile(
    r"已经|截至|现有|迄今|已有|完成了|推出了|目前|现在|已(?:实现|推出|发布|启动|设立|建成|开始|开通|成立|完成|经|获得|达到)"
)
UNCERTAIN = re.compile(r"考虑|议题|设想|问题|不确定|尚未|暂未|未明确|待定|是否|预计|意向|计划")
NEGATIVE = re.compile(
    r"^(?:目前|现在|暂时|对|我认为|我觉得|这个|其实|还|并|都|我们|这个问题|答案是|答案当然是|当然|肯定){0,4}(?:没有|不是|并非|不对|未曾|不会|不可能|未必|不能|从未|做不到|不一定|没有过|不考虑|不计划|不打算)"
)
DECLARED = re.compile(r"已经|是|已成|成为|会|正在|计划|有|将|属于|均")
EXCLUDES = re.compile(
    r"否认|没有|并不|不是|并非|不同意|未必|尚未|无法|还没|尚无|并未|不能|未达|不再|暂无|不曾|不可能|可能|不一定"
)
BOUND = re.compile(
    r"^.{0,2}(?:公司|行业|市场|大家|这个|每个|一些|很多|多家|我们|品牌|客户|用户|领域|企业|以及|他们|各方|团队|主要|管理|项目|无论|目前|针对|其中|员工|技术|未来|产品|通过|领导|整个|对于|一是|二是|同时|都是|对此|任何|当前)$"
)
REJECT = re.compile(
    r"只是|假设|如果|若要|倘若|能否|并非|否定|不要|不会|未能|不一定|不是|没有|改为|取消|代为|仅有|只有|提问|是否|另外|讨论|待定|各自|分别由|或者|或是|由谁|需要确认"
)
CLAUSE = re.compile(r"(?:[^,]|(?<=\d),(?=\d{3}(?:\D|$)))+")
MAX_UNITS = 86
MAX_PARTS = 16


@dataclass(frozen=True)
class Observation:
    values: dict
    channel: str
    points: list


def point(rows, x):
    result = proposition.Support(rows[x.turn]["id"], x.start, x.end).public()
    result["cited"] = x.cited
    return result


def normalize(s):
    return paths.words(roles.norm(s))


def signatures(line):
    for block, part in enumerate(SPLIT.split(roles.norm(line))):
        if not part:
            continue
        who = ""
        previous = ""
        for piece in CLAUSE.findall(part):
            if name := ATTRIBUTION.match(piece):
                who = topic_alignment.SIGN.match(piece)[0]
                piece = piece[name.end() :]
                previous = ""
            if len(piece) < 2:
                continue
            if topic_alignment.BOUNDARY.match(piece):
                previous = ""
            sections = re.split(
                r"(?=旨在|从而|为了|以便|进而|以实现|以支持|以达到|以提升|以提高|以降低|以满足|以促进|以推动)",
                piece,
            )
            for value in sections:
                if len(value) < 3:
                    continue
                yield block, who, value, previous
                previous = value


def actors(fragment):
    match = PREDICATE.search(fragment)
    if not match or not 2 <= match.start() <= 38 or len(fragment) - match.start() < 4:
        return (), None
    key = fragment[: match.start()]
    names = JOIN.split(key)
    if not 1 <= len(names) <= 4 or not all(
        2 <= len(n) <= 16 and not BOUND.fullmatch(n) and not re.search(r"[0-9「」“”]", n)
        for n in names
    ):
        return (), None
    return names, fragment[match.start() :]


def bounded(value):
    return max(0.0, min(1.0, value))


def shared(a, ws, scores):
    keys = seq.features(a)
    total = fsum(scores.get(k, 1.0) for k in keys) or 1.0
    result = []
    for v in ws:
        seen = keys & v.pairs
        if not seen and len(keys) > 2:
            result.append(0.0)
        else:
            overlap = fsum(scores[k] for k in seen) / total
            ordered = support_alignment.subsequence(a, v.mask)
            result.append(bounded(0.57 * overlap + 0.43 * ordered))
    return result


def masked(s, window, indices, values):
    return max((values[i] for i in indices if s in window[i].body), default=0.0)


def best(indices, values):
    return max((values[i] for i in indices), default=0.0)


def pair(terms, a, b, values, previous, left, right, source):
    """Loss from requiring both predicates in an ordered, related utterance."""
    jointly = same_turn = same_topic = linked = forward = 0.0
    # Build the best right-hand witness per turn and per sentence before
    # constraining the left side. A weaker early span can still provide
    # the only explicit link, so the unconstrained maximum cannot prune it.
    per_turn = {}
    per_sentence = {}
    for j in terms:
        node = source[j]
        per_turn[node.turn] = max(per_turn.get(node.turn, 0.0), values[j])
        per_sentence[node.turn, node.position] = j
    for x in terms:
        one = previous[x]
        v = source[x]
        jointly = max(jointly, one + values[x])
        same_turn = max(same_turn, one + per_turn[v.turn])
        if v.bridge or CAUSAL.search(v.body):
            linked = max(linked, one + values[x])
        for j in (x, per_sentence.get((v.turn, v.position + 1))):
            if j is None:
                continue
            amount = one + values[j]
            forward = max(forward, amount)
            if CAUSAL.search(source[j].body) or v.bridge:
                same_topic = max(same_topic, amount)
    cost = a + b
    combined = max(linked, same_topic)
    return {
        "apart": (cost - jointly) * 0.5,
        "attribution": (cost - same_turn) * 0.5,
        "backward": (same_turn - forward) * 0.5,
        "link_loss": (cost - combined) * 0.5,
        "aligned": min(a, b),
        "single": jointly * 0.5,
        "forward": forward * 0.5,
        "cross": float(source[left].turn != source[right].turn),
        "reorder": float(left > right),
        "shared": float(left == right),
        "coherent": combined * 0.5,
    }


def examine(local, refs, text):
    if not predicate_review.bounded(local, refs, text):
        return None
    rows, line = support_policy.normalized(local, text)
    sources = list(claim_chain.sentences(rows, refs))
    terms = list(signatures(line))
    if not 1 <= len(sources) <= MAX_UNITS or not 1 <= len(terms) <= MAX_PARTS:
        return None
    inside = [i for i, v in enumerate(sources) if v.cited]
    real = [i for i in inside if not sources[i].asking]
    if not inside:
        return None
    speakers = {s.who for s in sources}
    answers = real or inside
    counts = Counter(token for v in sources for token in v.pairs)
    weights = {k: 1.0 / (1 + count) for k, count in counts.items()}
    cache = {}

    def measure(q):
        key = normalize(q)
        if key not in cache:
            cache[key] = shared(key, sources, weights)
        return cache[key]

    results = {}
    evidence = []

    def record(key, value):
        results.setdefault(key, []).append(bounded(value))

    def offer(key, value, *places):
        if value > 0.025:
            evidence.append((value, key, list(dict.fromkeys(places))))

    aliases = {i: support_probe.alias(sources[i].who)[0] for i in inside}
    for _block, who, item, prior in terms:
        values = measure(item)
        k = max(answers, key=values.__getitem__)
        p = sources[k]
        top = values[k]
        ask = max(inside, key=values.__getitem__)
        anywhere = max(range(len(values)), key=values.__getitem__)
        not_cited = values[anywhere] - values[ask]
        orphan = 1 - top
        speaker = topic_alignment.resolve(who, speakers)
        signed = (
            top - best([i for i in answers if aliases[i] == speaker], values) if speaker else 0.0
        )
        prompted = values[ask] - top if real else values[ask]
        record("outside", not_cited)
        record("asked", prompted)
        record("attributed", signed)
        record("floor", orphan)
        record("absent", float(top == 0))
        record("at_risk", float(top < 0.30))
        record("strong", float(top > 0.66))
        record("quoted_elsewhere", float(not_cited > 0.22))
        record("signed", float(bool(who)))
        record("question", float(p.asking))
        record("support", top)
        record("plan", float(bool(FUTURE.search(p.body)) and not FUTURE.search(item)))
        record("result", float(bool(ALREADY.search(item)) and not ALREADY.search(p.body)))
        record("negation", float(bool(EXCLUDES.search(p.body)) != bool(EXCLUDES.search(item))))
        record("same_scope", float(bool(UNCERTAIN.search(p.body)) == bool(UNCERTAIN.search(item))))
        record("predicate", float(bool(PREDICATE.search(item))))
        if signed > 0.22:
            offer("voice", signed, k)
        if not_cited > 0.11:
            offer("outside", not_cited, k, anywhere)
        if prompted > 0.13:
            offer("premise", prompted, ask, k)
        heads, body = actors(item)
        if body:
            action = measure(body)
            j = max(answers, key=action.__getitem__)
            source = sources[j]
            best_body = action[j]
            support = []
            record("joint_actor", float(len(heads) > 1))
            for term in heads:
                subject = normalize(term)
                direct = masked(subject, sources, answers, action)
                mentioned = [z for z in answers if subject in sources[z].body]
                at = [z for z in inside if subject in sources[z].body]
                context = any(subject in w.body for w in sources)
                support.append(direct)
                outside = best_body - direct
                record("name_missing", float(not context))
                record("name_present", float(bool(mentioned)))
                record("name_in_prompt", float(bool(at) and not mentioned))
                record("name_witness", direct)
                record("detached", outside)
                record("local_actor", min(direct, best_body))
                record("unsupported_actor", best_body * float(not mentioned))
                record("other_action", outside * float(bool(mentioned)))
                record("actor_ask", best_body * float(bool(at) and not mentioned))
                if mentioned and outside > 0.08:
                    alt = max(mentioned, key=action.__getitem__)
                    record("switch", float(source.who != sources[alt].who) * outside)
                    offer("actor", outside, alt, j)
                elif at and not mentioned and best_body > 0.20:
                    offer("premise", best_body * 0.80, at[0], j)
            if len(heads) > 1:
                gap = max(support) - min(support)
                record("asymmetry", gap)
                record("joint", min(support))
                if gap > 0.08:
                    absent = heads[support.index(min(support))]
                    alt = next((h for h in inside if normalize(absent) in sources[h].body), None)
                    if alt is not None:
                        record("unequal", gap)
                        offer("split", gap * 1.10, alt, j)
        if not prior:
            continue
        m = measure(prior)
        h = max(answers, key=m.__getitem__)
        prev = sources[h]
        peak = m[h]
        relation = bool(PURPOSE.search(item) or RESULT.match(item) or MEANS.search(prior))
        method = bool(MEANS.search(prior))
        implicit = bool(PURPOSE.search(item) or method and RESULT.match(item))
        f = pair(answers, peak, top, values, m, h, k, sources)
        for name, amount in f.items():
            record(name, amount)
            if relation:
                record("edge_" + name, amount)
        record("goal", float(implicit))
        record("method", float(method))
        record("association", float(relation))
        record("chain", float(prev.who != p.who) * f["aligned"])
        record("adjacent", float(prev.turn == p.turn and abs(prev.position - p.position) <= 1))
        if relation:
            record("edge_unsupported", orphan)
            record("edge_weak", 1 - f["aligned"])
            record("claimed_link", float(implicit) * f["link_loss"])
            record("rel_jump", float(implicit) * f["attribution"])
            record("no_mention", float(implicit and not CAUSAL.search(p.body + prev.body)))
            record(
                "purpose_change",
                float(bool(PURPOSE.search(item) and not PURPOSE.search(p.body))) * f["apart"],
            )
            record("link_credible", float(p.bridge and prev.turn == p.turn and h <= k <= h + 1))
            dissent = 1.0 - f["coherent"]
            strength = f["link_loss"] * 1.4 + f["attribution"] * 0.75 + orphan * 0.36
            if method or implicit:
                strength += 0.11 * dissent
            if f["apart"] > 0.07 or orphan > 0.4:
                offer("link", strength, h, k)
    normalized = roles.norm(line)
    answering = {v.who for v in sources if v.cited and not v.asking and v.who}
    group = bool(AMBIGUOUS.search(normalized))
    obligation = bool(ASSIGNMENT.search(normalized) and not SPEECH.search(normalized))
    false_scope = (
        group
        and obligation
        and len(answering) == 1
        and len(refs) > 1
        and not any(ASSIGNMENT.search(sources[i].body) for i in real)
    )
    if false_scope and real:
        offer("assignment", 1.5, real[0], real[-1])
    # An adjacent question may establish a contradiction. It cannot prove an affirmative answer.
    if (
        DECLARED.search(normalized)
        and not EXCLUDES.search(normalized)
        and not SPEECH.search(normalized)
    ):
        claim = seq.features(normalize(normalized))
        if len(claim) >= 6:
            for k in real:
                x = sources[k]
                if not x.turn or x.position > 0 or not NEGATIVE.match(x.body):
                    continue
                prev = rows[x.turn - 1]
                if (
                    not proposition.is_question(prev)
                    or not prev.get("speaker")
                    or prev["speaker"] == rows[x.turn].get("speaker")
                ):
                    continue
                prompt = seq.features(normalize(prev["text"]))
                ratio = seq.cover(claim, prompt)
                record("denied_premise", ratio)
                if ratio >= 0.40:
                    at = next(
                        (
                            j
                            for j, unit in enumerate(sources)
                            if unit.turn == x.turn - 1 and unit.asking
                        ),
                        None,
                    )
                    if at is not None:
                        offer("denial", ratio * 1.8, k, at)
    features = dict(
        units=len(terms) / MAX_PARTS,
        fragments=len(sources) / MAX_UNITS,
        authors=min(len(answering), 5) / 5,
        multiple=float(len(refs) > 1),
        speech=float(bool(SPEECH.search(normalized))),
        broad=float(group),
        duty=float(obligation),
        unassigned=float(false_scope),
        future=float(bool(FUTURE.search(normalized))),
        actual=float(bool(ALREADY.search(normalized))),
        question_omission=float(not real),
        equivocal=float(bool(REJECT.search(normalized))),
    )
    for key, series in results.items():
        features["high_" + key] = max(series)
        features["mean_" + key] = fsum(series) / len(series)
    power, name, anchors = max(evidence, key=lambda r: r[0], default=(0.0, "plain", [inside[0]]))
    features["strength"] = bounded(power)
    return Observation(
        {k: round(v, 6) for k, v in features.items()},
        name,
        [point(local, sources[i]) for i in anchors],
    )
