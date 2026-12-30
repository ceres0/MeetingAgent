"""Compare support after restricting the utterance, speaker, time or direction.

Map each part to raw source positions separately. A mention outside the chosen
evidence is a competitor only. Scores are computed locally on bounded text.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import predicate_review, proposition, slot_alignment, support_policy

SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
UNIT = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
ALIAS = r"(?:发言人|参会者|提问)[a-z](?![a-z])"
SAID = r"(?:认为|建议|强调|介绍|表示|分享|提出|指出|说|解释|回应|补充|提到|询问|问及|谈及|认为|提及|提倡|主张)"
SIGN = re.compile(
    r"^("
    + ALIAS
    + r")(?P<joint>(?:(?:以及|与|和|、|及)(?:(?:发言人|参会者|提问))?[a-z](?![a-z])){0,4})(?:均|共同|一致|都)?(?:"
    + SAID
    + r"[:,]?|[：:]|(?=负责|将|需要|应当|是否|计划|对|通过|已|同意|在))"
)
ROLE = re.compile(r"(?:发言人|参会者|提问)[a-z]")
PARTS = re.compile(r"[^,，。；;!?：:\n]+")
LINK = re.compile(
    r"从而|旨在|用以|因为|因此|为了|可以让|有助于|有望使|促使|导致|源于|进而|得益于|带来|依靠|以便|以(?=支持|实现|确保|优化|提高|增加|扩大|降低|满足|达到)"
)
TRAIT = re.compile(
    r"着重|重点|关注|负责|计划|已经|将会|推出|推出了|提出|回应|提出了|投产|投建|投资于|采用|表示|希望|宣布|确认|考虑|同意|承担|协助|监管|提供|通过|进行|发起|持有|管理|设立|建议|主导|开发|认为|是由|以|正在|承诺|强调|坚持|披露|基于|因|在|对|由|将|拟"
)
COMMON = re.compile(
    r"^(?:我们|你们|大家|有人|公司|双方|该方|部分|这边|企业|相关|问题|某些|一些|各方|行业|市场|整体|他们|这些|下一步|未来|现在|当时|人员|方面|计划|已经|原来|重点|其中|会议|团队|集团|该公司|管理层|因为|另外|主要|客户|产品|技术|平台|阶段|投资者|项目|业务|目前|现阶段|当前|回答|建议|答复|董事长|主持人|代表|问题|原因|最终|未来发展)$"
)
HISTORY = re.compile(
    r"当时|原本|原先|最初|此前|过去|曾经|一开始|那时|之前|最早|[一二三四五六七八九十两\d]+年前|先后"
)
SHIFT = re.compile(r"现在|如今|目前|转向|转为|转型|后来|而今|才进入|直到|之后|转到|现已")
NORM = re.compile(
    r"(?:应该|不应|应当|建议|应(?=当|具备|该|以|从|加强|保持|聚焦|重视|通过|将|坚持|关注|把|明确|提供)|有必要|需要|值得|希望|可以|有潜力|有机会|必须|最好)"
)
PENDING = re.compile(
    r"能否|是否|未知|待定|没有给出|未给出|未明确|未回答|未确认|没有明确|尚未|未获答复|不确定|没有提供|未提供|未说明|有待|不清楚|待确认|还没"
)
ACTUAL = re.compile(
    r"已经|已(?:经|于|有|在|经|被|完成|采取|审批|启动|落实|明确|确定|决定|达到)|决定|确认|批准|通过了|承诺|确定|达成|明确|落地了|保证|规定|必须|负责|应由|委托|授权|不会|计划|同意|将(?:在|于|由|会)|如期|一致|必然"
)
NEG = re.compile(
    r"不能|不再|不得|不可能|拒绝|没有|并非|不是|不会|未曾|反对|无关|暂停|取消|停止|否认|否决|从未|暂缓"
)
CONDITION = re.compile(
    r"如果|假如|倘若|一旦|除非|前提|在.{1,12}条件下|只有|才能|才可以|方可|有可能|也许|或许|可能会|预计|必须先"
)
WHY = re.compile(
    r"何以|为何|为什么|原因|缘由|动因|动力|是什么.{0,5}(?:使|让|促成|吸引)|如何看待|出于什么|动机|考虑是什么|出发点|初衷"
)
CAUSE = re.compile(r"源于|源自|由于|取决于|得益于|基于|来自|出于|归因于|因为")
END = re.compile(
    r"从而|旨在|为了|用来|以便|以期|以支持|以提升|以实现|以应对|以推动|以帮助|最终目标|目的是"
)
STEP = re.compile(r"通过|借助|依靠|利用|凭借|采用|实行|采取|依托")
SPECS = re.compile(
    r"包括|三个|四个|几类|分别|分为|第一|一是|方面|首先|其次|其次是|最后|以下|一方面"
)
ALLOWANCE = re.compile(
    r"建议|希望|可以|值得|机会|潜力|要点|原则|要素|思考|要求|比如|例子|看法|想法|总结"
)
STRONG = re.compile(
    r"促使|所以|原因|因此|意味着|因为|使得|起因|根源|目的是|从而|导致|出于|驱动|为了|促成|动机|最初|机会|初衷|结果|在于|取决于|之所以|体现在"
)
POINTS = 3


@dataclass(frozen=True)
class Text:
    row: int
    author: str
    ref: bool
    question: bool
    start: int
    end: int
    text: str
    grams: frozenset


@dataclass(frozen=True)
class Profile:
    values: dict
    issue: str
    proof: tuple


def terms(s):
    """Keep punctuation boundaries. Count each feature once per fragment."""
    f = set()
    for item in UNIT.findall(ROLE.sub(" ", s.casefold())):
        if item.isascii():
            if len(item) >= 2:
                f.add(item)
            continue
        f.update(item[i : i + 2] for i in range(len(item) - 1))
    return frozenset(f)


def segments(local, refs):
    for i, row in enumerate(local):
        name = roles.norm(row.get("speaker") or "")
        question = proposition.is_question(row)
        for match in SENTENCE.finditer(row["text"]):
            raw = roles.norm(match[0])
            if not (words := terms(raw)):
                continue
            yield Text(
                i,
                name,
                row["id"] in refs,
                question or raw.endswith("?"),
                match.start(),
                match.end(),
                raw,
                words,
            )


def units(line):
    """Each named speaker is separately responsible for a shared predicate."""
    for raw in SENTENCE.findall(line):
        owners = ()
        for s in PARTS.findall(raw):
            if name := SIGN.match(s):
                owners = (name[1], *(name[1][:-1] + k for k in re.findall("[a-z]", name["joint"])))
                s = s[name.end() :]
            start = 0
            for link in LINK.finditer(s):
                if link.start() - start >= 4 and len(s) - link.end() >= 3:
                    yield s[start : link.start()], owners
                    start = link.start()
            if len(s[start:]) >= 3:
                yield s[start:], owners


def value(v):
    return min(1.0, max(0.0, v))


def direction(matrix):
    """Best monotone path, allowing consecutive claims to share one sentence."""
    if not matrix or not matrix[0]:
        return 0.0
    previous = [0.0] * len(matrix[0])
    for row in matrix:
        carry = 0.0
        out = []
        for score, total in zip(row, previous, strict=True):
            carry = max(carry, total)
            out.append(carry + score)
        previous = out
    return max(previous) / len(matrix)


def point(local, unit):
    p = proposition.Support(local[unit.row]["id"], unit.start, unit.end).public()
    p["cited"] = unit.ref
    return p


def owner_prefix(chunk):
    hit = TRAIT.search(chunk)
    if not hit or not 2 <= hit.start() <= 14 or hit.end() + 2 >= len(chunk):
        return ""
    key = chunk[: hit.start()].strip("“”‘’《》 ")
    if COMMON.fullmatch(key) or re.search(
        r"我们|目前|的|针对|他人|方面|问题|希望|这次|而且|对于|有关|可能|因为|未来|由于|今后|过程",
        key,
    ):
        return ""
    return key if re.fullmatch(r"[a-z一-鿿]{2,14}", key) else ""


def compare(local, refs, text):
    if not predicate_review.bounded(local, refs, text) or len(text) > 360:
        return None
    local, claim = support_policy.normalized(local, text)
    line = roles.norm(claim)
    parts = [(s, owners, terms(s)) for s, owners in units(line) if terms(s)]
    if not 1 <= len(parts) <= 16:
        return None
    pool = list(segments(local, refs))
    if not 1 <= len(pool) <= 86:
        return None
    cited = [i for i, x in enumerate(pool) if x.ref]
    if not cited:
        return None
    declarative = [i for i in cited if not pool[i].question]
    speakers = {pool[i].author for i in declarative}
    uncited = [i for i, x in enumerate(pool) if not x.ref and not x.question]
    frequency = Counter(t for x in pool for t in x.grams)
    words = set().union(*(s for _, _, s in parts))
    weights = {t: 1 / math.sqrt(1 + frequency[t]) for t in words}

    # Sorting makes feature rounding independent of interpreter hash seeds.
    def size(t):
        return math.fsum(weights[w] for w in t)

    def overlap(terms, group):
        return size(terms.intersection(group)) / max(1e-6, size(terms))

    boxes = [u.grams & words for u in pool]
    union = set().union(*(boxes[i] for i in cited))
    answers = set().union(*(boxes[i] for i in declarative))
    uncov = set().union(*(boxes[i] for i in uncited))
    questions = union - answers
    named = defaultdict(set)
    by_row = defaultdict(set)
    for i in declarative:
        named[pool[i].author].update(boxes[i])
        by_row[pool[i].row].update(boxes[i])

    def best_span(weighted, scope):
        return max(scope, key=weighted.__getitem__, default=None)

    cover = overlap(words, union)
    response = overlap(words, answers)
    features = {
        "covered": cover,
        "reply": response,
        "asks": overlap(words, questions),
        "external": overlap(words, uncov - union),
        "unseen": 1 - overlap(words, union | uncov),
        "turns": len(refs) / 5,
        "authors": len(speakers) / 5,
        "labels": len({k for _, names, _ in parts for k in names}) / 5,
        "sentences": len(cited) / 36,
        "unique_words": len(words) / 85,
        "parts": len(parts) / 12,
        "max_turn": max((overlap(words, x) for x in by_row.values()), default=0.0),
        "max_byline": max((overlap(words, x) for x in named.values()), default=0.0),
    }
    snippets = "。".join(pool[i].text for i in declarative)
    aliases = set()
    for key, rx in (
        ("when", CONDITION),
        ("plan", NORM),
        ("fixed", ACTUAL),
        ("negative", NEG),
        ("unknown", PENDING),
        ("because", CAUSE),
        ("goal", END),
        ("path", STEP),
        ("time", SHIFT),
        ("past", HISTORY),
        ("link", LINK),
        ("enumerate", SPECS),
        ("opinion", ALLOWANCE),
        ("explicit", STRONG),
    ):
        features["claim_" + key] = bool(rx.search(line))
        features["source_" + key] = bool(rx.search(snippets))
    # Compare coverage with each class of potentially ambiguous premises removed.
    for key, rx in [
        ("qualified", CONDITION),
        ("marked", LINK),
        ("negative", NEG),
        ("temporal", SHIFT),
    ]:
        evidence = set().union(*(boxes[i] for i in declarative if not rx.search(pool[i].text)))
        features["depends_" + key] = response - overlap(words, evidence)
    by_sentence = [overlap(words, b) for b in boxes]
    primary = best_span(by_sentence, cited)
    second = best_span(by_sentence, [i for i in cited if i != primary])
    features["primary"] = by_sentence[primary]
    features["runner_up"] = by_sentence[second] if second is not None else 0.0
    features["nearest_outside"] = max((by_sentence[i] for i in uncited), default=0.0)
    features["contrast_topic"] = max(0.0, features["nearest_outside"] - features["primary"])
    features["sufficiency_loss"] = response - features["max_byline"]
    features["prompted"] = any(WHY.search(pool[i].text) and pool[i].question for i in cited)
    features["why_then_reply"] = any(
        WHY.search(pool[i].text)
        and pool[i].question
        and any(
            pool[j].row == pool[i].row + 1 and pool[j].author != pool[i].author for j in declarative
        )
        for i in cited
    )

    matrix = []
    trace = []
    tests = []
    past = None
    details = defaultdict(list)
    for part, owners, f in parts:
        aliases.update(owners)
        sim = [overlap(f, b) for b in boxes]
        best = best_span(sim, cited)
        chosen = best_span(sim, declarative)
        outside = best_span(sim, uncited)
        author = pool[best].author
        strength = sim[best]
        high = sim[chosen] if chosen is not None else 0.0
        alternative = sim[outside] if outside is not None else 0.0
        joint = [overlap(f, named.get(o, set())) for o in owners]
        proof = min(joint, default=overlap(f, answers))
        matrix.append([sim[i] for i in declarative])
        trace.append(best)
        movement = float(len(trace) > 1 and author != pool[trace[-2]].author)

        def observe(**values):
            for k, v in values.items():
                details[k].append(v)

        observe(
            covered=overlap(f, union),
            best=strength,
            reply=high,
            meaning=proof,
            loss=overlap(f, union) - strength,
            misplaced=max(0.0, strength - proof),
            uncited=alternative,
            gain=max(0.0, alternative - strength),
            movement=movement,
            question=max(0.0, strength - high),
            short=len(f) <= 3,
        )
        if len(f) >= 3 and alternative > strength and outside is not None:
            tests.append((alternative - strength, "outside", best, outside))
        if owners:
            observe(
                ownership=proof,
                dispersion=max(joint) - min(joint),
                missing=not set(owners) <= speakers,
            )
            absent = [i for i in declarative if pool[i].author == owners[joint.index(proof)]]
            weakest = best_span(sim, absent)
            if high > proof:
                tests.append(
                    (high - proof, "shared" if len(owners) > 1 else "voice", chosen, weakest)
                )
        if (head := owner_prefix(part)) and not any(
            head in pool[i].text or head in pool[i].author for i in cited
        ):
            others = [i for i in uncited if head in pool[i].text and pool[i].author not in speakers]
            actor = best_span(sim, others)
            observe(other_subject=actor is not None, unknown_subject=1)
            if actor is not None:
                observe(stranded=high * min(1, len(head) / 3), displaced=sim[actor])
                tests.append((0.7 + 0.3 * high, "actor", best, actor))
        is_end = bool(END.search(part))
        is_link = bool(LINK.search(part) or STEP.search(part))
        if past is not None and (is_link or past[2] or slot_alignment.RESULT.match(part)):
            prev, scores, _ = past
            a, b = pool[prev], pool[best]
            pair = min(scores[prev], strength)
            anchored = max(min(sim[i], scores[i]) for i in cited)
            advance = b.row > a.row or (a.row == b.row and b.start >= a.start)
            past_before = any(
                HISTORY.search(pool[i].text) and pool[i].row == b.row and i <= best for i in cited
            )
            change = bool(SHIFT.search(b.text) and past_before)
            prior_scope = any(
                STRONG.search(pool[i].text) and pool[i].row == b.row and abs(i - best) <= 1
                for i in cited
            )
            # A goal that is only a later state of the example may be
            # incompatible with the earlier motive attributed in the claim.
            span = pair - anchored
            observe(
                link_overlap=anchored,
                relation_gap=span,
                reversed=span * int(not advance),
                different=span * int(a.author != b.author),
                remote=span * min(1, abs(prev - best) / 3),
                weak=span * int(not prior_scope),
                future_goal=is_end and change,
                confound=change,
                goal_loss=is_end * (1 - strength),
                explained=prior_scope * strength,
            )
            if is_end and change:
                tests.append((0.8 + strength * 0.2, "time", prev, best))
            if span > 0:
                tests.append((span, "link", prev, best))
        past = (best, sim, is_link)
    for k, values in details.items():
        features["top_" + k] = max(values)
        features["mean_" + k] = math.fsum(values) / len(values)
        features["low_" + k] = min(values)
    aligned = direction(matrix)
    features["consistent"] = aligned
    features["backwards"] = direction(matrix[::-1])
    features["order_loss"] = features.get("mean_reply", 0.0) - aligned
    features["sentence_count"] = len(set(trace)) / len(trace)
    features["quotes"] = len({pool[i].row for i in trace}) / len(refs)
    features["speakers"] = len({pool[i].author for i in trace}) / len(trace)
    features["shared"] = any(len(owners) > 1 for _, owners, _ in parts)
    features["correct_name"] = bool(aliases) and aliases <= speakers
    features["speaker_missing"] = bool(aliases - speakers)
    features["letter_keep"] = len({c for c in line if c in snippets}) / max(1, len(set(line)))
    features = {k: round(value(float(v)), 6) for k, v in features.items() if v > 1e-6}
    _, reason, lead, other = max(tests, key=lambda x: x[0], default=(0.0, "", primary, None))
    ids = list(dict.fromkeys(i for i in (lead, other, primary) if i is not None))[:POINTS]
    if reason:
        features["site_" + reason] = 1.0
    return Profile(features, reason, tuple(point(local, pool[i]) for i in ids))
