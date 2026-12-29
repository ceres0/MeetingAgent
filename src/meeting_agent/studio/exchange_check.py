"""Cross-turn checks for short, cited answers.

Do not promote adjacent utterances into citations. The reader can visit them
as local context. We test support direction, the source of an attribution,
and whether removing an uncited speaker loses an entire asserted fact.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio.turn_alignment import Alignment, folded, surface

REASONS = {
    "exchange_speaker": "这句话可能把一方的表态归给了另一方。",
    "exchange_join": "关联两处发言时，简写可能添加了没有依据的因果关系。",
    "exchange_credit": "有一项具体内容出现在另一处发言里，原引用可能不完整。",
    "exchange_position": "提问、建议和共同确认的范围不同，请核对原话。",
    "exchange_condition": "原话中的前提或不确定性可能在合并时丢失。",
}
DETAILS = {
    "voice": "归属的发言人和最匹配的原话来自不同说话人。",
    "absent": "简写明确标出了这位发言人，但引用里没有这位说话人的解释。",
    "reported": "原文确有这句话，标注的说话人与引文不符。",
    "hypothesis": "提问中给出的说法没有在答复中得到确认。",
    "addressee": "提问者称呼了对方，但不能据此认定是谁作答。",
    "adoption": "原话把这件事作为设想或举例，改写可能把它当成正式提议。",
    "uncited": "这处信息只在未引用的发言中找到。相邻发言仅供回查。",
    "other_voice": "还有一处发言提到相同事项，不能确定表态归谁。",
    "question": "原文在询问这件事，简写却像是给出了确定回答。",
    "collective": "只找到一方的表态，没有找到各方都确认的依据。",
    "invented": "因果解释中的一端未能在引文里定位，请核对是否加入了推测。",
    "separated": "两项陈述分别出现，未找到连接它们的因果依据。",
    "reversal": "原话中原因和结果的方向与改述相反。",
    "replacement": "原话表达先后或相关，尚不足以确认直接因果。",
    "condition": "原话先给出条件才说明结果，改述中没有找到这个条件。",
}
VERBS = r"说明|说|指[出明]|提[出及到问醒议]|介绍|强调|建议|希望|认为|确认|表示|负责|询问|回[应答]|承诺|坦言|反映|补充|要求|支持|跟进|主张|分享|承担|质疑|申明|承接|决定|解释|澄清|推荐|举例|赞同|问|赞成|同意|否认"
SAY = re.compile(
    r"^(?:方|则|也|在会上|进一步|还|将|已|就此|曾|主要|方面|同样|同时|先后|先|后|并|随后|明确|承诺|，|,|\s|：|:){0,3}(?:"
    + VERBS
    + ")"
)
BOUNDARY = re.compile("[。!?\n;]")
SPLIT = re.compile("[,。!?\n;:]")
COLLECTIVE = re.compile(
    "(?:各方|双方|大家|与会者|全体|会议)(?:均|都|已|达成|共同|一致|同意|予以|普遍|全部|同时){0,3}(?:确认|商定|决定|共识|认可|同意|支持|承诺|认为|建议|提出|赞同|指出)"
)
ENDORSE = re.compile(
    r"同意|就这样|没有异议|无异议|赞同|可行|认可|没问题|共识|支持|一致|赞成|确实如此"
)
ASKED = re.compile(
    r"[?？]|请问|能否|可否|有没有|如何|哪[些个]|什么|为什|是否|为何|谁来|要不要|对不对|想知道|想请教"
)
DESCRIBES = re.compile(
    "提问|询问|问及|问到|想知道|想了解|想请教|关心|关注|讨论|提到|是否|问题|质疑|请问|谈到|[?？]"
)
FACT = re.compile(
    "实现|已有|需要|有了|属于|计划|预计|导致|造成|使用|采用|目前|宣布|项目|已经|业务|负责|确认|达成|同意|合作|表示|将于|推进|提出|建议|具备|推出|提升|成立|支持|介绍|要求|决定|认为|正在|决定|认可|开发|不再|明确|并未|生产|可以|担任|请求|强调|参与|完成|希望|不能|研发|实施|提供|愿意|由|将在|发行|[0-9]|是"
)
LINK = re.compile(
    "导致|因此|所以|促使|因而|造成|致使|使得|引发|引起|从而|带动|源于|归因于|得益于|取决于|因(?!.{0,1}(?:素|应|果|缘|特))|推动|以致|赖于|由此|基于"
)
CAUSAL = re.compile(
    "导致|因此|因为|原因|促使|因而|造成|致使|使得|引发|引起|从而|带动|源于|归因|得益|取决|以致|来自|影响|以便|推动|驱动|带来|所以|促进|凭借|基于|随着|有利|基於|由于|有助|帮助|通过|藉由|有益|受益|借助|协助|反映|这使|之故|有关|以此|所致|造成|增进|利用"
)
WEAKEN = re.compile(
    "可能|有望|大概|预计|或许|打算|希望|建议|设想|考虑|有利|助于|规划|假如|不排除|若(?!干)|前提|如果|一旦|计划|想要|或将|倾向|说不定|應該|应该|可以"
)
CONDITION = re.compile(
    r"假如|除非|一旦|如果|倘若|若(?!干)|前提下|情况下|条件下|通过后|经.{1,10}批准后|达到.{1,8}后|才可以|才能"
)
REVERSE = re.compile("源于|归因于|得益于|取决于|因为|因|由于|赖于")
MEETING_VERB = re.compile(
    "决定|确认|同意|已经|达成|将会|承诺|负责|实施|完成|批准|拍板|采取|确定|获得|采购|启动|交付|授权|存在|成为|引入"
)
REFERENCE = re.compile("如前所述|以上|请查阅|详见|详阅|相关公告|定期报告|以公告为准|感谢.*关注")


@dataclass(frozen=True)
class Lead:
    code: str
    kind: str
    strength: int
    evidence: tuple

    def public(self, mode, action):
        return {
            "route": {
                "action": action,
                "mode": mode,
                "check": "exchange",
                "detail": DETAILS[self.kind],
            },
            "review_evidence": list(self.evidence),
        }


def aliases(index):
    candidates = {}
    for speaker in set(index.speakers):
        if (
            not speaker
            or len(speaker) > 36
            or speaker in ("我", "大家", "未知", "你", "他", "您", "发言人", "某", "主持")
        ):
            continue
        candidates.setdefault(speaker, set()).add(speaker)
        match = re.fullmatch(
            r"(?:发言人|参会者|〔成员|成员|嘉宾|发言者|speaker)[\s\-]*([a-z]|[甲乙丙丁戊己庚辛壬癸])〔?〕?",
            speaker,
        )
        if match:
            candidates.setdefault(match[1], set()).add(speaker)
            candidates.setdefault("发言人" + match[1], set()).add(speaker)
    return {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1}


def introductions(index, claim):
    actors = aliases(index)
    if not actors:
        return
    pattern = re.compile("|".join(re.escape(k) for k in sorted(actors, key=lambda x: (-len(x), x))))
    reports = []
    for match in pattern.finditer(claim):
        a, b = match.span()
        if a and (
            claim[a - 1].isascii()
            and claim[a - 1].isalnum()
            or claim[a - 1] in "为与由让给向和及请对从、"
        ):
            continue
        if a and len(match[0]) == 1 and claim[a - 1] not in " ,:;。!?及":
            continue
        following = claim[b:]
        verb = SAY.match(following)
        quoted = following.startswith(("：", ":", "“", "「"))
        if not (verb or quoted):
            continue
        if verb:
            b += verb.end()
        reports.append((a, b, actors[match[0]]))
    for i, (_, end, who) in enumerate(reports):
        limit = reports[i + 1][0] if i + 1 < len(reports) else len(claim)
        piece = claim[end:limit].strip(" ,:;")[:164]
        if piece:
            yield who, piece


def usable(match, least=3):
    return bool(
        match and match.covered >= least - 1 and match.longest >= least and match.weight >= 1.3
    )


def margin(best, other):
    return best.weight - (other.weight if other else 0)


def exact_report(index, claim):
    """A literal quotation reports speech, including a question as a question."""
    actors = aliases(index)
    m = re.fullmatch(
        r"""(.{1,36}?)(?:说|提到|表示|问|回答|写道)\s*[: ]?\s*([「『“"])(.+)([」』”"])[。.!]?""",
        claim,
        flags=re.S,
    )
    if not m or m[1] not in actors or m[2] + m[4] not in ("「」", "『』", "“”", '""'):
        return None
    who = actors[m[1]]
    hits = [
        j for j in sorted(index.cited) if folded(index.turns[j]["text"]).strip() == m[3].strip()
    ]
    if not hits:
        return None
    if any(index.speakers[j] == who for j in hits):
        return True
    if not all(index.speakers[j] for j in hits):
        return None
    j = hits[0]
    proof = {
        "ref": index.turns[j]["id"],
        "start": 0,
        "end": len(index.turns[j]["text"]),
        "kind": "voice",
        "cited": True,
    }
    return Lead("exchange_speaker", "reported", 3, (proof,))


def participant(index, claim):
    for pos, (who, piece) in enumerate(introductions(index, claim)):
        if pos >= 12:
            break
        relevant = {i for i, v in enumerate(index.speakers) if v == who}
        ranked = index.rank(piece)
        correct = ranked.top(relevant)
        alternative = ranked.top(set(range(len(index.turns))) - relevant)
        # Distinguish a missing citation from a changed voice. Some speakers
        # are mentioned as third parties in another speaker's reported speech.
        if (
            not relevant & index.cited
            and correct
            and usable(correct, 3)
            and correct.ratio(ranked.total) >= 0.48
            and not any(who in folded(index.turns[k]["text"]) for k in index.cited)
        ):
            cited = ranked.top(index.cited)
            if (
                who in ("提问方", "提问人", "提问者", "记者", "投资者")
                and cited
                and cited.ratio(ranked.total) >= 0.32
            ):
                continue
            if (not cited or margin(correct, cited) >= 1.25) and len(who) >= 2:
                support = [index.mark(correct, "context")]
                if cited:
                    support.append(index.mark(cited, "anchor"))
                yield Lead("exchange_credit", "absent", 2, tuple(support))
                continue
        if not usable(alternative, 3):
            continue
        row = index.turns[alternative.turn]
        if who in folded(row["text"]) or not index.speakers[alternative.turn]:
            continue
        if correct and correct.ratio(ranked.total) >= 0.47:
            continue
        if alternative.ratio(ranked.total) < 0.55 or margin(alternative, correct) < 1.8:
            continue
        evidence = [index.mark(alternative, "voice")]
        if correct:
            evidence.append(index.mark(correct, "contrast"))
        literal = surface(piece.strip("“”「」:。")).text
        exact = literal and literal in index.windows[alternative.turn].text
        if exact and len(literal) >= 5:
            yield Lead("exchange_speaker", "reported", 3, tuple(evidence))
        else:
            absent = not (relevant & index.cited)
            hard = (
                alternative.longest >= 5 and absent and (not correct or correct.weight < 1.0)
            ) or (
                alternative.covered >= 5 and alternative.ratio(ranked.total) >= 0.85 and not correct
            )
            yield Lead(
                "exchange_speaker",
                "voice" if hard else "other_voice",
                2 if hard else 1,
                tuple(evidence),
            )


def missing(index, claim):
    if not index.context:
        return
    for part in SPLIT.split(claim)[:32]:
        if len(part) < 4 or REFERENCE.search(part):
            continue
        rank = index.rank(part)
        alt = rank.top(index.context)
        actual = rank.top(index.cited)
        if not usable(alt, 3) or alt.ratio(rank.total) < 0.58 or margin(alt, actual) < 3:
            continue
        raw = folded(index.turns[alt.turn]["text"])
        if ASKED.search(raw) and not DESCRIBES.search(part):
            continue
        if actual and actual.ratio(rank.total) > 0.28:
            continue
        if REFERENCE.search(raw):
            continue
        n = len(surface(part).text)
        complete = (
            alt.covered >= 5
            and alt.ratio(rank.total) >= 0.8
            and (alt.longest >= 7 or alt.covered >= 8)
        )
        explicit = FACT.search(part) or DESCRIBES.search(part)
        if not (complete or explicit or len(part) >= 6 and len(rank.values) == 1):
            continue
        support = [index.mark(alt, "context")]
        if actual:
            support.append(index.mark(actual, "anchor"))
        hard = complete and bool(explicit) and alt.longest / max(n, 1) >= 0.40
        yield Lead("exchange_credit", "uncited", 2 if hard else 1, tuple(support))


def mention(index, ranked):
    best = ranked.top(index.cited)
    if usable(best):
        return best
    return ranked.top(index.context)


def endpoints(claim, m):
    prev = BOUNDARY.split(claim[: m.start()])[-1].strip(" ,")
    nxt = BOUNDARY.split(claim[m.end() :], maxsplit=1)[0].strip(" ,")
    word = m[0]
    if word == "因" and (m.start() and claim[m.start() - 1] in "原因基" or nxt.startswith("素")):
        return
    if word in ("因", "因为", "由于"):
        # 因 A，B vs B 是因为 A. Do not reverse a causal prefix.
        bits = re.split(r",|因此|所以|导致|而(?:使|引)", nxt, maxsplit=1)
        if (
            len(bits) == 2
            and len(bits[0]) >= 3
            and len(bits[1]) >= 3
            and (len(prev) < 4 or prev.endswith(("公司", "指出", "认为", "表示")))
        ):
            yield bits[0], bits[1], False
            return
    if prev and nxt:
        yield prev.split(",")[-1][-34:], nxt.split(",")[0][:34], bool(REVERSE.fullmatch(word))


def causal(index, claim):
    for n, m in enumerate(LINK.finditer(claim)):
        if n >= 12:
            break
        for a, b, reverse in endpoints(claim, m):
            if len(a) < 3 or len(b) < 3:
                continue
            first = index.rank(a)
            second = index.rank(b)
            left = mention(index, first)
            right = mention(index, second)
            if not usable(left) or not usable(right):
                # A confident claim introduces a mechanism that appears in
                # neither the cited turns nor the rest of this exchange.
                pair = [(a, first, left), (b, second, right)]
                for n, (_, _, e) in enumerate(pair):
                    absent, ranked, _ = pair[1 - n]
                    if not usable(e, 4) or e.turn not in index.cited or ranked.total >= 1.0:
                        continue
                    if m[0] not in (
                        "导致",
                        "从而",
                        "造成",
                        "源于",
                        "因此",
                        "使得",
                        "促使",
                        "归因于",
                        "引发",
                        "因而",
                    ):
                        continue
                    pending = surface(absent)
                    if (
                        len(pending.text) < 4
                        or WEAKEN.search(claim)
                        or DESCRIBES.search(absent)
                        or not re.search(
                            "[一-鿿]{2}", folded(index.turns[e.turn]["text"][e.start : e.end])
                        )
                    ):
                        continue
                    if len(set(pending.text) - set("".join(w.text for w in index.windows))) < 2:
                        continue
                    # Cited mechanisms may be paraphrases. Only add a notice
                    # when the source already supplies a causal explanation.
                    existing = any(
                        CAUSAL.search(folded(index.turns[i]["text"])) for i in index.cited
                    )
                    yield Lead(
                        "exchange_join",
                        "invented",
                        1 if existing else 2,
                        (index.mark(e, "anchor"),),
                    )
                continue
            if left.ratio(first.total) < 0.5 or right.ratio(second.total) < 0.5:
                continue
            if left.turn == right.turn and (
                max(left.start, right.start) < min(left.end, right.end)
            ):
                continue
            left_text = folded(index.turns[left.turn]["text"])
            right_text = folded(index.turns[right.turn]["text"])
            inferred = first.top(index.cited)
            # Look for positive support before using another clause as
            # counterevidence. Preserve causal explanations in reordered form.
            supported = False
            reversed_direction = False
            for j in index.cited | {left.turn, right.turn}:
                x = first.top({j})
                y = second.top({j})
                if not usable(x) or not usable(y):
                    continue
                line = index.turns[j]["text"]
                start, end = sorted((x.start, y.start))
                between = folded(line[min(x.end, y.end) : end])
                whole = folded(line[max(0, start - 18) : max(x.end, y.end) + 8])
                arrow = LINK.search(between)
                if arrow and arrow[0] in {
                    "导致",
                    "造成",
                    "引发",
                    "使得",
                    "源于",
                    "归因于",
                    "得益于",
                }:
                    original = bool(REVERSE.fullmatch(arrow[0])) ^ (x.start > y.start)
                    if (
                        reverse != original
                        and x.longest >= 4
                        and y.longest >= 4
                        and min(x.end, y.end) <= end
                    ):
                        reversed_direction = True
                        continue
                if CAUSAL.search(whole) or re.search(
                    "原因|从而|因|所致|有益|受|依托|为了|希望|所以", whole
                ):
                    supported = True
                    break
            if supported:
                continue
            evidence = (
                index.mark(left, "effect" if reverse else "cause"),
                index.mark(right, "cause" if reverse else "effect"),
            )
            if reversed_direction:
                yield Lead("exchange_join", "reversal", 3, evidence)
                continue
            if m[0] in ("推动", "基于", "所以") and (
                left.turn == right.turn or CAUSAL.search(left_text + right_text)
            ):
                continue
            if m[0] == "因" and not (len(a) >= 4 and len(b) >= 4):
                continue
            if not inferred and not second.top(index.cited):
                continue
            if WEAKEN.search(a + " " + b) and not re.search("确定|已经", a + b):
                continue
            if left.turn != right.turn:
                if (
                    CAUSAL.search(left_text)
                    or CAUSAL.search(right_text)
                    or any(
                        CAUSAL.search(folded(index.turns[k]["text"]))
                        for k in index.cited
                        if k not in (left.turn, right.turn)
                    )
                ):
                    continue
                if ASKED.search(left_text + right_text) and DESCRIBES.search(claim):
                    continue
                # Stronger than ungrounded glue: two distinct statements
                # with good anchors and no relation in any cited turn.
                strong = left.longest + right.longest >= 8 and m[0] not in ("推动", "基于", "带动")
                yield Lead("exchange_join", "separated", 2 if strong else 1, evidence)
                continue
            raw = index.turns[left.turn]["text"]
            span = folded(raw[min(left.start, right.start) : max(left.end, right.end)])
            if ASKED.search(span) and DESCRIBES.search(claim):
                continue
            if re.search(
                "因此|因为|故|促使|造成|原因|以便|影响|相关因素|致使|得益|受益|借助|由于|通过|所以|有助",
                span,
            ):
                continue
            if re.search(
                "相关|有关|之后|随后|以前|同时|另外|此外|另一方面|先后|后来|然后|并且|当时|[,。;]",
                span,
            ):
                strong = (
                    m[0] in ("导致", "造成", "源于", "因此", "使得", "引发", "归因于", "促使")
                    and left.longest + right.longest >= 8
                )
                yield Lead("exchange_join", "replacement", 2 if strong else 1, evidence)


def stance(index, claim):
    if COLLECTIVE.search(claim):
        authored = [j for j in index.cited if not ASKED.search(folded(index.turns[j]["text"]))]
        if len(set(index.speakers[j] for j in authored)) < 2 and not any(
            ENDORSE.search(folded(index.turns[j]["text"]))
            or COLLECTIVE.search(folded(index.turns[j]["text"]))
            for j in index.cited
        ):
            best = index.rank(claim).top(index.cited)
            if usable(best):
                yield Lead("exchange_position", "collective", 2, (index.mark(best, "voice"),))
    for part in BOUNDARY.split(claim)[:32]:
        if len(part) < 5 or DESCRIBES.search(part):
            continue
        r = index.rank(part)
        queries = {j for j in index.cited if ASKED.search(folded(index.turns[j]["text"]))}
        answer = r.top(index.cited - queries)
        asking = r.top(queries)
        if not usable(asking, 5) or asking.ratio(r.total) < 0.8:
            continue
        if answer and answer.ratio(r.total) >= 0.25:
            continue
        text = folded(index.turns[asking.turn]["text"])
        if not text.rstrip().endswith("?"):
            continue
        if any(ENDORSE.search(folded(index.turns[i]["text"])) for i in index.cited - queries):
            continue
        yield Lead(
            "exchange_position",
            "question",
            2 if MEETING_VERB.search(part) else 1,
            (index.mark(asking, "question"),),
        )


def conditions(index, claim):
    if CONDITION.search(claim) or WEAKEN.search(claim) or DESCRIBES.search(claim):
        return
    for j in sorted(index.cited):
        original = index.turns[j]["text"]
        text = folded(original)
        for n, m in enumerate(CONDITION.finditer(text)):
            if n >= 6:
                break
            if m.start() >= len(original):
                continue
            tail = text[m.end() : m.end() + 65]
            if m[0] in {"条件下", "前提下", "情况下", "才可以", "才能"}:
                tail = tail.lstrip(" ,")
            else:
                parts = tail.split(",", 1)
                if len(parts) != 2:
                    continue
                tail = parts[1]
            clause = SPLIT.split(tail)[0]
            if len(clause) < 4:
                continue
            source = surface(clause)
            best = Alignment([{"id": "c", "text": claim}], ["c"]).rank(clause).top({0})
            if not usable(best, 4) or best.covered / max(len(source.text) - 1, 1) < 0.42:
                continue
            zone = folded(claim[max(0, best.start - 10) : best.end + 5])
            if not MEETING_VERB.search(zone) or re.search(
                "须|要是|前提|计划|按照|根据|考虑|在.*时|需|后", zone
            ):
                continue
            # Re-locate the cue in the unmodified source; normalization
            # may expand a ligature. Never guess a UI offset.
            where = [i for i in range(len(original)) if folded(original[i : i + len(m[0])]) == m[0]]
            if len(where) != 1:
                continue
            offset = where[0]
            yield Lead(
                "exchange_condition",
                "condition",
                2,
                (
                    {
                        "ref": index.turns[j]["id"],
                        "start": offset,
                        "end": offset + len(m[0]),
                        "kind": "condition",
                        "cited": True,
                    },
                ),
            )


# A nominal reference in a question is not a speech attribution.
SALUTE = re.compile(
    r"^(?:请问|您好[, ]?|尊敬的|你好[, ]?)?([一-鿿]{1,4}(?:董事长|总经理|经理|教授|主任|部长|总监|博士|先生|女士|老师|总|董))[,: !]"
)
TRANSFER_VERB = re.compile(
    "说明|建议|表示|回应|回答|答复|指出|强调|明确|解释|介绍|表态|确认|阐述|分析"
)
IMPACT = re.compile(
    "实现|提高|提升|降低|增强|改善|减少|加速|增加|扩大|避免|形成|促进|推动|建立|产生|有效"
)
UNSUPPORTED = re.compile(
    "因此|所以|导致|造成|源于|归因于|从而|使得|取决于|引发|正因|促使|因而|主要原因是|主要系|因.{2,12}而"
)
SIMILAR = re.compile(
    "有助于|有利于|所以|因为|造成|导致|原因|促使|使得|得益|受益|归因|从而|推动|引发|带动|影响|因此|助力|提升|提高|促进|增强|帮助|推动|做到|改善|避免|带来"
)


def inferred(index, claim):
    for j in sorted(index.cited):
        source = index.turns[j]["text"]
        text = folded(source)
        if m := SALUTE.match(text):
            title = m[1]
            if re.search(
                re.escape(title)
                + r"(?:在|就|将|先|也|说明了)?"
                + r"(?:"
                + TRANSFER_VERB.pattern
                + r")",
                claim,
            ) and not any(
                title in index.speakers[k] or (k != j and title in folded(index.turns[k]["text"]))
                for k in index.cited
            ):
                end = min(len(source), m.end(1))
                if folded(source[m.start(1) : end]) == title:
                    yield Lead(
                        "exchange_speaker",
                        "addressee",
                        2,
                        (
                            {
                                "ref": index.turns[j]["id"],
                                "start": m.start(1),
                                "end": end,
                                "kind": "question",
                                "cited": True,
                            },
                        ),
                    )
        if not text.endswith("?") or len(text) > 200:
            continue
        # Isolate the actual interrogative nucleus before comparing the
        # question with its response. A reply may explicitly affirm it.
        premise = BOUNDARY.split(text[:-1])[-1]
        q = re.sub(
            "请问|能否|是否|会不会|有没有|怎么|如何|为何|为什么|何时|几时|什么时候|可不可以|贵|吗|呢|[，,]",
            "",
            premise,
        )
        fragment = surface(q).text
        if len(fragment) < 5:
            continue
        for part in SPLIT.split(claim)[:24]:
            if DESCRIBES.search(part) or WEAKEN.search(part) or not FACT.search(part):
                continue
            phrase = surface(part).text
            common = next(
                (
                    fragment[i : i + 6]
                    for i in range(len(fragment) - 5)
                    if fragment[i : i + 6] in phrase
                ),
                None,
            )
            if not common:
                continue
            if any(
                common in index.windows[k].text or ENDORSE.search(folded(index.turns[k]["text"]))
                for k in index.cited
                if k != j
            ):
                continue
            ranks = index.rank(part)
            main = ranks.top({j})
            backup = ranks.top(index.cited - {j})
            if (
                usable(main, 6)
                and main.ratio(ranks.total) >= 0.78
                and (not backup or backup.ratio(ranks.total) < 0.32)
            ):
                yield Lead("exchange_position", "hypothesis", 2, (index.mark(main, "question"),))


def unsupported_result(index, claim):
    """Require support for the consequence of a newly asserted mechanism."""
    for i, m in enumerate(UNSUPPORTED.finditer(claim)):
        if i >= 8:
            break
        prefix = BOUNDARY.split(claim[: m.start()])[-1].strip(" ,")[-38:]
        right = SPLIT.split(claim[m.end() :].lstrip(" ,"), maxsplit=1)[0][:28]
        if (
            not prefix
            or len(right) < 2
            or WEAKEN.search(right)
            or (ASKED.search(right) and not (m[0] == "取决于" and right.startswith("是否")))
        ):
            continue
        if (
            (DESCRIBES.search(right) and not (m[0] == "取决于" and right.startswith("是否")))
            or m[0] in ("所以", "因此")
            and DESCRIBES.search(prefix)
        ):
            continue
        a = index.rank(prefix)
        b = index.rank(right)
        head = a.top(index.cited)
        tail = b.top(index.cited)
        if not head:
            continue
        if not usable(tail, 3) and IMPACT.search(right) and b.total < 2.5:
            # An added benefit absent from the exchange. Generic outcomes
            # can paraphrase source verbs; compare content after the verb.
            content = IMPACT.sub("", right)
            if (
                len(content) < 3
                or len(set(content) - set("".join(index.windows[k].text for k in index.cited))) < 2
            ):
                continue
            if not usable(head):
                continue
            repeating = any(IMPACT.search(folded(index.turns[k]["text"])) for k in index.cited)
            yield Lead(
                "exchange_join", "invented", 1 if repeating else 2, (index.mark(head, "anchor"),)
            )
        elif (
            m[0] == "取决于"
            and "是否" in right
            and not any(
                re.search(
                    "取决于|视.{1,10}而定|条件|才能|如果|关键|前提", folded(index.turns[k]["text"])
                )
                for k in index.cited
            )
        ):
            if usable(tail, 3):
                yield Lead(
                    "exchange_join",
                    "replacement",
                    2,
                    (index.mark(head, "effect"), index.mark(tail, "cause")),
                )
        elif m[0] in ("导致", "造成", "引发") and len(right) <= 3 and "因" in prefix and not tail:
            mechanism = prefix.rsplit("因", 1)[1]
            if len(mechanism) >= 3 and not index.rank(mechanism).values and usable(head):
                yield Lead("exchange_join", "invented", 2, (index.mark(head, "anchor"),))


TOOLS = (participant, inferred, causal, unsupported_result, stance, conditions, missing)


def choose(turns, refs, claim, *, strict=False, exhaustive=False, trace=None):
    if not 2 <= len(turns) <= 25 or len(claim) > 800 or not claim or not 1 <= len(refs) <= 5:
        return None
    if any(len(t["text"]) > 1000 for t in turns) or sum(len(t["text"]) for t in turns) > 7200:
        return None
    query = folded(claim)
    index = Alignment(turns, refs)
    if len(index.cited) != len(refs):
        return None
    quote = exact_report(index, query)
    if quote is not None:
        if trace is not None:
            trace.append("quotation")
        return None if quote is True else quote
    best = None
    for func in TOOLS:
        if not exhaustive:
            if func is causal and not LINK.search(query):
                continue
            if func is unsupported_result and not UNSUPPORTED.search(query):
                continue
            if func is participant and not any(index.speakers):
                continue
            if func is conditions and not MEETING_VERB.search(query):
                continue
            if func is missing and not index.context:
                continue
        if trace is not None:
            trace.append(func.__name__)
        for item in func(index, query):
            if best is None or item.strength > best.strength:
                best = item
            if not exhaustive and item.strength >= 3:
                return item
    return best


def nearby(turns, positions, refs):
    """Citations take precedence. Never exceed four turns on either side."""
    cited = {positions[k] for k in refs}
    if any(len(turns[i]["text"]) > 1000 for i in cited):
        return []
    used = sum(len(turns[i]["text"]) for i in cited)
    local = set(cited)
    for distance in range(1, 5):
        for i in sorted(cited):
            for j in (i - distance, i + distance):
                if (
                    j in local
                    or not 0 <= j < len(turns)
                    or len(local) >= 25
                    or turns[j].get("part") != turns[i].get("part")
                ):
                    continue
                n = len(turns[j]["text"])
                if n <= 1000 and used + n <= 7200:
                    local.add(j)
                    used += n
    return [turns[i] for i in sorted(local)]


def assess(turns, positions, refs, claim, *, strict=False, balanced=False, earlier=None):
    if len(turns) < 2 or len({turns[positions[k]].get("part") for k in refs}) > 1:
        return None
    local = nearby(turns, positions, refs)
    lead = choose(local, refs, claim, strict=strict)
    if lead is None:
        return None
    threshold = 1 if strict else 2
    take = lead.strength >= threshold
    if not take and earlier:
        return None
    mode = "strict" if strict else "balanced" if balanced else "auto"
    action = "withhold" if take else "remind"
    return lead.code, lead.public(mode, action)
