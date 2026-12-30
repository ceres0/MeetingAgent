"""Find the specific action, speaker, or purpose that needs a second reading.

An attribution requires stronger evidence than a mention. The tests operate
on adjacent named turns in one file and never generate a substitute quote.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import premise_map as spans
from meeting_agent.studio import support_policy


@dataclass(frozen=True)
class Dispute:
    kind: str
    evidence: tuple


SAID = re.compile(
    r"(?:负责|承担|分工为|职责[是为])(?:说明|阐述|解答|回答|介绍|讲解|提出|提及|回应|表达|讨论|分享|解释|分析|汇报|谈及)"
)
AUTHORIZED = re.compile(
    r"负责|指派|委托|分工|任务|交给|交由|安排|专门请|由.{1,16}(?:介绍|回答|说明|回应)|(?:请|有请).{1,16}(?:说|分享|说明|讲解|介绍|答复)|(?:我|我们)(?:来|要|主要)(?:介绍|回答|说明|解答)"
)
SPEAKER = re.compile(
    r"(?:发言人|参会者)[a-z]|各方|各位|双方|人们|小组|公司|[\u3400-\u9fff]{1,5}(?:部|团队)"
)
SUBJECT = re.compile(
    r"^(?:此外,|另外,)?([a-z0-9一-鿿]{2,14}?)(?:未来|目前|正在|已经|也|仍|将|曾)?(?:正在|已经|在|由|负责|将|已|提出|重视|强调|主导|投入|关注|致力于|专注于|计划|持续|通过|开展|决定|推动|执行)"
)
WISH = re.compile("期待|希望|盼望|要求|呼吁|建议|恳请|请求|敦促|请其")
OBJECT = re.compile("团队|公司|中心|集团|政府|平台|厂商|部门|员工|厂家|委员会|供应商|客户|企业")
TEAM = re.compile(r"主导|负责|承接|承担|牵头|负责实施|交给|授权|提供")
PREDICATE = re.compile(r"([a-z0-9一-鿿]{2,14}?)(?:主导|负责|牵头|承接|承担)([^;。?!,]{4,88})")
ORDER = re.compile(r"[、]|(?:以及|和|及|与)(?!其他|时|其)")
COOPERATE = re.compile("共同|分工|合作|联合|协同|一同|共同负责|联手")
PROPOSAL = re.compile("任务|指派|分工|职责|责任|必须|交付|完成|落实|执行|担任")
AIM = re.compile(
    r"旨在|以便|从而|为了|目的是|意在|用于|目标是|(?<!可)以(?=提升|实现|支持|应对|保证|增强|降低|推动|减少|优化|获取|扩大|促进)"
)
ANSWER_CUE = re.compile(
    r"适应|提高|改善|减少|增加|降低|扩大|推动|带动|保障|扩展|有助|满足|帮助|需要|为|解决|实现|借助|生产|打造|提高|助力|应对|避免|获得|为了|目的|作用|促进|增强|能够|更好|考虑|希望|能让|尝试"
)
SUGGEST = re.compile(
    r"可能|期待|希望|需要|建议|请求|请|考虑|尚未|尚需|尚无|未明确|不确定|有待|有望|应当|应该|拟|表示|发言人|参会者"
)
EDGE = re.compile(
    r"旨在|以便|从而|有助于|为了|目的是|意在|使得|促使|出于|导致|带来|驱动|推动|用于|得益于|因此|进而|(?<!可)以(?=提升|实现|支持|应对|保证|增强|降低|推动|减少|优化|获取|扩大|促进)"
)
CHECK = re.compile(
    r"通过|借助|合作|采取|推出|行动|投入|推进|提升|实施|利用|将|采用|重视|加强|引入|依托|发展"
)
WEAK = re.compile(
    r"设想|仍需|不一定|不能确定|是否|可能|尚未|没有|未能|未知|不明|未确定|能否|并不|难以|并未"
)
PUNCT = re.compile(r"[。;?!]")


def dispute(local, refs, text):
    if not 4 <= len(local) <= 25 or not 1 <= len(refs) <= 5 or len(text) > 360:
        return None
    local, claim = support_policy.normalized(local, text)
    line = roles.norm(claim)
    if not (
        SAID.search(line) or SUBJECT.search(line) or EDGE.search(line) or PREDICATE.search(line)
    ):
        return None
    all_units = list(spans.segments(local, refs))
    if not 1 <= len(all_units) <= 86:
        return None
    declared = [s for s in all_units if s.ref]
    answers = [u for u in declared if not u.question]
    if not answers:
        return None

    def problem(reason, *items):
        return Dispute(
            reason, tuple(spans.point(local, s) for s in dict.fromkeys(items) if s is not None)[:3]
        )

    if (
        (m := SAID.search(line))
        and (
            SPEAKER.search(line[: m.start()])
            or any(s.author and line[: m.start()] == s.author for s in answers)
        )
        and not WEAK.search(line[: m.end()])
    ):
        # Giving an answer is not itself proof that the speaker was assigned that duty.
        if not any(AUTHORIZED.search(s.text) for s in declared):
            topic = spans.terms(line[m.end() :])
            best = max(answers, key=lambda s: len(s.grams & topic))
            if topic & best.grams:
                return problem("duty" if PROPOSAL.search(line[: m.start()]) else "discourse", best)

    possible = None
    for sentence in PUNCT.split(line):
        if not sentence:
            continue
        if not SUGGEST.search(sentence[:20]) and (actor := SUBJECT.match(sentence)):
            who = actor[1]
            if len(who) >= 3 and OBJECT.search(who):
                parts = [u for u in answers if who in u.text]
                for u in parts:
                    at = u.text.index(who)
                    near = u.text[max(0, at - 9) : at + len(who) + 8]
                    name = who in near and (
                        (("对" + who) in near or ("对于" + who) in near)
                        or bool(WISH.search(near.split(who)[0]))
                    )
                    if (
                        len(parts) == 1
                        and name
                        and WISH.search(near)
                        and not TEAM.search(near)
                        and len((spans.terms(sentence) - spans.terms(who)) & u.grams) >= 2
                    ):
                        return problem("recipient", u)
        if (act := PREDICATE.search(sentence)) and not WEAK.search(sentence):
            who, items = act.groups()
            pieces = ORDER.split(items)
            if 2 <= len(pieces) <= 6 and all(2 <= len(v) <= 24 for v in pieces):
                mentions = [u for u in answers if who in u.text and TEAM.search(u.text)]
                if mentions:
                    titles = [
                        s
                        for s in mentions
                        if ("由" + who + act[0][len(who) : len(who) + 2]) in s.text
                        or who + act[0][len(who) : len(who) + 2] in s.text
                    ]
                    if titles and not COOPERATE.search(sentence[: act.end()]):
                        role = set().union(*(s.grams for s in titles))
                        listed = [spans.terms(v) for v in pieces]
                        for idx, topic in enumerate(listed):
                            # Shared words such as "验收" cannot tie two distinct
                            # objects to the same owner. Compare discriminating terms.
                            rest = set().union(*(v for i, v in enumerate(listed) if i != idx))
                            t = topic - rest
                            if not t or t & role:
                                continue
                            partner = next(
                                (
                                    s
                                    for s in answers
                                    if s not in titles
                                    and who in s.text
                                    and COOPERATE.search(s.text)
                                    and t & s.grams
                                ),
                                None,
                            )
                            if partner and any(len(f & role) >= 2 for f in listed):
                                return problem("shared", titles[0], partner)
                    facts = [spans.terms(v) for v in pieces]
                    source = set().union(*(s.grams for s in answers))
                    group = set().union(*(s.grams for s in mentions))
                    # At least one item is tied to this actor, but a second
                    # specific object has no textual anchor in any cited reply.
                    if any(len(t & group) >= 2 for t in facts) and any(
                        len(t) >= 3 and not t & source for t in facts
                    ):
                        return problem("member", mentions[0])

        for edge in EDGE.finditer(sentence):
            lhs = sentence[: edge.start()]
            rhs = sentence[edge.end() :].split(",")[0]
            terms = spans.terms(rhs)
            if len(terms) < 3 or len(lhs) < 4 or WEAK.search(sentence):
                continue
            qs = [u for u in all_units if u.question]
            if (
                AIM.match(sentence, edge.start())
                and len(answers) <= 3
                and sum(len(u.text) for u in answers) <= 70
                and CHECK.search(lhs) is None
            ):
                background = set().union(*(u.grams for u in answers))
                known = spans.terms(lhs) & background
                residue = terms - spans.terms(lhs)
                if (
                    len(known) >= 2
                    and len(residue) >= 2
                    and len(residue - background) >= 2
                    and len(residue & background) <= 1
                    and not any(
                        ANSWER_CUE.search(u.text) or spans.STRONG.search(u.text) for u in answers
                    )
                ):
                    possible = problem(
                        "appended", max(answers, key=lambda u, item=known: len(item & u.grams))
                    )
            if not qs:
                continue
            # Common action verbs may form labels ("innovation-driven",
            # "joint promotion"). Require a cited question or an explicit
            # purpose clause and exclude a phrase quoted as a title.
            if not AIM.match(sentence, edge.start()):
                qs = [u for u in qs if u.ref]
                if not qs or any(edge[0] + rhs[:2] in u.text for u in answers):
                    continue
            if any(
                edge[0] in u.text and any(t in u.text for t in terms) for u in answers
            ) and not AIM.match(sentence, edge.start()):
                continue
            text_left = spans.terms(lhs)
            if len(text_left) < 3:
                continue
            question = max(qs, key=lambda u, t=terms: len(t & u.grams))
            action = max(answers, key=lambda u, t=text_left: len(t & u.grams))
            explicit = set().union(*(u.grams for u in answers))
            if (
                len(text_left & action.grams) >= 2
                and len(terms & question.grams - explicit) >= 2
                and len(terms & question.grams) >= len(terms) * 0.4
                and len(terms & explicit) < len(terms) * 0.33
            ):
                if not any(
                    len(terms & u.grams) >= 2 and spans.STRONG.search(u.text) for u in answers
                ):
                    return problem("purpose", action, question)
    return possible
