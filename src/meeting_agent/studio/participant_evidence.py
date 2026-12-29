"""Verify which participant performed an action, separately from who spoke.

Build an ephemeral index for the same bounded context used by multi-turn review.
Only an explicit contrast or an independently corroborated gap can change a
decision. Never learn speaker names or assume that "the company" is the parent.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import exchange_check as baseline
from meeting_agent.studio.evidence_paths import MORE, WHY
from meeting_agent.studio.turn_alignment import Alignment, folded, surface

SUBJECT = re.compile(
    r"本公司|我公司|我司|本集团|母公司|子公司|分公司|控股公司|参股企业|实际控制人|大股东|股东|"
    r"主管部门|管理层|董事会|政府|客户|用户|供应商|经销商|承包商|服务商|生产商|品牌方|投资人|"
    r"买方|卖方|供方|需方|合作方|合作伙伴|第三方|采购方|委托方|承接方|甲方|乙方|"
    r"行业|产业|公司|集团|总部|部门|团队|银行|协会|员工|消费者|厂商|学校|企业|平台"
)
QUOTE = re.compile("咨询|提问|请问|追问|是否|想问|有无|能否|询问|待确认|[?？]")
SPEECH = re.compile("认为|回应|强调|提到|介绍|建议|承诺|表示|指出|说明|询问|提出|坦言")
DECIDE = re.compile(
    r"(?:各方|双方|全体|参会人|与会者|大家|会议)(?:均|都|一致|共同|明确|已经|已|普遍|也|表示){0,2}(?:支持|接受|通过|承诺|决定|同意|主张|认为|认定|确认|赞同|认可|达成|商定|反对)"
)
CLAUSE = re.compile(r"[,，。；;!！?？:\n]")
VERB = re.compile(
    r"(?:需要|必须|积极|继续|正在|主要|目前|双方|仍在|可以|已经|还将|会|将|来|共|正|已|愿意|拟|负责|承诺|计划|提供|由){0,5}"
)
ACTIVITY = re.compile(
    "负责|承担|申请|提供|执行|开展|采购|开发|完成|验证|供应|销售|生产|制定|启动|申报|交付|拥有|审批|研发|注册|发起|承办|推动|投资|同意|派出|引入|筹备|支持|维护|主持|履行|处于|进入"
)
WEAK = re.compile(
    "可能|有意愿|探讨|建议|讨论|如果|是否|如有|提及|提到|有望|比如|例如|没有|未能|尚未|不要|并非"
)
SCOPE = re.compile(r"作为|担任|属于|担负|身为|系(?:本|其|公司)?|是(?:本|其|公司)?")
ON_BEHALF = re.compile(r"通过|经由|由|经|委托|用|交给|让|依靠|依托|凭借|借助|转给|提供给")
GROUPS = {
    "sector": {"行业", "产业"},
    "host": {"公司", "我公司", "我司", "本公司"},
    "affiliate": {"子公司", "分公司", "控股公司", "参股企业"},
    "controller": {"股东", "大股东", "实际控制人"},
    "demand": {"买方", "需方", "客户", "用户", "消费者", "采购方"},
    "supply": {"供应商", "生产商", "供方", "卖方", "服务商", "厂商"},
}
ROLE_TYPES = {v: group for group, values in GROUPS.items() for v in values}

TEXT = {
    "group": ("exchange_position", "这几段只找到一位发言人表达该立场，不能据此确认所有人都同意。"),
    "owner": ("exchange_speaker", "动作与原话接近，但描述的执行方或对象变了，请核对谁在做这件事。"),
    "role": (
        "exchange_speaker",
        "原话区分了本方角色和另一家机构。改述可能把身份放在了另一方身上。",
    ),
    "question": ("exchange_position", "关键对象仅出现在提问或设想中，请核对答复方是否确认。"),
    "split": ("exchange_speaker", "两个不同对象的进展被接到了一起，请分开核对各自的状态。"),
    "outside": ("exchange_credit", "涉及另一方的关键信息未找到对应引用。可回看这段发言。"),
    "passive": ("exchange_speaker", "相同动作出现在原话的被动表述中，执行方可能被当成了对象。"),
    "voice": ("exchange_speaker", "原话提及了这位人士，但后面的独立意见未必出自此人。"),
}


CHARACTERS = MORE | str.maketrans("冊畢", "册毕")


def norm(text):
    return folded(text.translate(CHARACTERS))


@dataclass(frozen=True)
class Evidence:
    kind: str
    proof: tuple
    confidence: int

    def public(self, mode, decision):
        code, text = TEXT[self.kind]
        return code, {
            "route": {
                "check": "participant",
                "detail": text,
                "mode": mode,
                "action": "withhold" if decision else "remind",
            },
            "review_evidence": list(self.proof),
        }


def mark(index, pos, kind="voice", phrase=None):
    t = index.turns[pos]
    a, b = 0, min(60, len(t["text"]))
    if phrase:
        view = index.windows[pos]
        anchor = surface(phrase).text
        loc = view.text.find(anchor)
        if loc >= 0 and anchor:
            a, b = view.span(loc, loc + len(anchor))
    return dict(ref=t["id"], kind=kind, start=a, end=b, cited=pos in index.cited)


def collective(index, claim):
    if not DECIDE.search(claim) or QUOTE.search(claim) or len(set(index.speakers) - {""}) < 2:
        return
    people = {index.speakers[i] for i in index.cited}
    if len(people) != 1 or not all(people):
        return
    texts = [norm(index.turns[i]["text"]) for i in sorted(index.cited)]
    if any(
        DECIDE.search(t)
        or re.search(
            "我们(?:都|一致)?(?:支持|确认|认可|决定|认为|同意)|全体|一致|达成|会议确认|代表(?:全体|各方|团队|大家)|团队共识|大家认为|会议决定",
            t,
        )
        for t in texts
    ):
        return
    speaker = next(iter(people))
    # Question/response labels need not denote a single individual.
    if speaker in ("提问方", "答复方", "主持人", "主持", "公司", "参会人"):
        return
    best = index.rank(claim).top(index.cited)
    if best:
        yield Evidence("group", (index.mark(best, "voice"),), 2)


def subject_atoms(t):
    """Return explicit subjects and inherited subjects of a short following predicate."""
    for clause in re.split("[。!?;\\n]", t)[:36]:
        previous = None
        for s in clause.split(",")[:12]:
            if len(s) < 2:
                continue
            parts = list(SUBJECT.finditer(s))
            chosen = None
            for m in parts:
                if m.start() > 16:
                    break
                prev = s[: m.start()]
                after = s[m.end() :]
                if (
                    not after
                    or after.startswith(("的", "向", "之间"))
                    or re.search(
                        "在|和|与|跟|作为|通过|由|对|按照|为|从|向|配合|给|及|支持|使用", prev
                    )
                ):
                    continue
                if prev and re.search(r"其|该", prev[-1:]):
                    continue
                if SPEECH.match(after) or SCOPE.match(after) or WEAK.search(prev):
                    continue
                if any(b.start() == m.end() for b in parts):
                    continue
                if not ACTIVITY.search(after[:9]):
                    continue
                chosen = (ROLE_TYPES.get(m[0], m[0]), m[0], after)
                previous = chosen[:2]
                break
            if chosen:
                yield chosen
            elif previous and not parts and ACTIVITY.match(s, VERB.match(s).end()):
                yield *previous, s
            elif len(s) > 6:
                previous = None


def same_action(a, b):
    for m in ACTIVITY.finditer(a):
        for n in ACTIVITY.finditer(b):
            if n[0] != m[0]:
                continue
            tail = a[m.end() : m.end() + 10]
            if len(tail) < 2:
                continue
            for size in range(min(len(tail), 8), 1, -1):
                if tail[:size] in b[n.end() : n.end() + 14]:
                    return len(m[0]) + size
    return 0


def swapped(index, claim, notes):
    if not ACTIVITY.search(claim):
        return
    by_actor = [
        (i, *v)
        for i in sorted(index.cited)
        if not QUOTE.search(notes[i])
        for v in subject_atoms(notes[i])
    ]
    for owner, who, act in subject_atoms(claim):
        if WEAK.search(act):
            continue
        found = [
            (same_action(act, action), pos, prior, term) for pos, prior, term, action in by_actor
        ]
        if any(n >= 4 and k == owner for n, i, k, t in found):
            continue
        if not found:
            continue
        hits, i, other, t = max(found)
        if hits < 4 or owner == other or who in t or t in who:
            continue
        # Only infer a change of ownership when the claim expressly names
        # another party or transfers a sector statement to one firm.
        if owner == "host" and other not in {"sector", "affiliate", "controller"}:
            continue
        yield Evidence("owner", (mark(index, i, "contrast", t),), 2 if hits >= 5 else 1)


def reassignment(index, claim, notes):
    """Does the same job turn from an identity into an intermediary?"""
    for i in sorted(index.cited):
        t = notes[i]
        for m in re.finditer(
            r"(?:公司|我方|我司|我们|本集团)(?:是|担任|作为|身为)([^,。;!?]{3,18})[,。;]", t
        ):
            role = m[1].strip()
            if not re.search(r"方|人|商|者|单位|主体|机构|代表|公司|角色", role):
                continue
            if role in claim and any(
                claim[g.end() :].startswith(role) for g in ON_BEHALF.finditer(claim)
            ):
                if not any(
                    re.search("(?:" + ON_BEHALF.pattern + ")" + re.escape(role), notes[k])
                    for k in index.cited
                ):
                    yield Evidence("role", (mark(index, i, "contrast", role),), 2)
        for m in re.finditer(
            r"被([一-鿿a-z]{2,9}?)(?:所)?(发起|审核|收购|注册|批准|选中|使用|邀请|要求|拒绝|接收|支持|撤销|认可|否决|委托|推荐|任命|处罚|委派|监督|开发)",
            t,
        ):
            if re.search(re.escape(m[2]) + r"(?:了|过)?" + re.escape(m[1]), claim):
                yield Evidence("passive", (mark(index, i, "voice", m[0]),), 2)


def named(index, claim, notes):
    """Binding to a named speaker should not absorb another speaker's opinion."""
    for j in sorted(index.cited):
        original = notes[j]
        phrase = re.match(
            r"([一-鿿a-z]{0,7}?(?:部长|主管|总监|经理|教授|老师|董事|主任|同事))(?:曾|有|也)?(?:"
            + SPEECH.pattern
            + r")([^,。;?!]+)[,。;?!](.*)",
            original,
        )
        if (
            not phrase
            or phrase[1] in index.speakers
            or not re.search("我们|我方|我自己|我认为|我觉得", phrase[3])
        ):
            continue
        match = re.search(
            re.escape(phrase[1]) + r"(?:曾|有|也)?(?:" + SPEECH.pattern + r")([^,。;?!]{5,})", claim
        )
        if match and not any(phrase[1] in notes[k] for k in index.cited if k != j):
            bag = surface(match[1]).text
            later = {bag[i : i + 3] for i in range(len(bag) - 2)}
            if sum(v in phrase[3] for v in later) >= 2 and not any(v in phrase[2] for v in later):
                yield Evidence("voice", (mark(index, j, "contrast", phrase[1]),), 2)


def activity_status(index, claim, notes):
    """If the same stage is both finished and current, look for two objects."""
    done = r"(?:已|已经|刚刚|刚)?完成了?([一-鿿a-z]{2,8})"
    active = re.compile(r"(?:正?处于|正在|尚在|仍在|进入|在做|进行)([^。;!?]{1,24})")
    if not active.search(claim):
        return
    for v in re.finditer(done, claim):
        word = v[1][:2]
        if word in ("日报", "一次", "所有", "该项", "当前", "本次", "年度", "阶段"):
            continue
        if not any(word in m[1] for m in active.finditer(claim[v.end() :])):
            continue
        prior = {j for j in index.cited if re.search("完成了?" + re.escape(word), notes[j])}
        during = {j for j in index.cited if any(word in m[1] for m in active.finditer(notes[j]))}
        for i in sorted(prior):
            for j in sorted(during - prior):
                if (
                    i == j
                    or i == 0
                    or j == 0
                    or not all(QUOTE.search(notes[k - 1]) for k in (i, j))
                ):
                    continue
                # Require two independently named subjects, with at least
                # one subject discriminator missing from the rendered summary.
                a, b = (notes[k - 1] for k in (i, j))
                if a == b:
                    continue

                def specifics(t):
                    return {
                        t[k : k + 3]
                        for k in range(len(t) - 2)
                        if t[k : k + 3] not in ("的进展", "进展如", "怎么样", "如何?")
                    }

                qa, qb = specifics(a), specifics(b)
                if (
                    len(qa & qb) < 2
                    or len(qa - qb) < 3
                    or len(qb - qa) < 3
                    or all(any(x in claim for x in bag) for bag in (qa - qb, qb - qa))
                ):
                    continue
                yield Evidence(
                    "split", (mark(index, i, "anchor", word), mark(index, j, "contrast", word)), 2
                )


def location(index, claim, notes):
    """Remove uncited turns one by one and locate lost, distinctive phrases."""
    if not index.context:
        return
    for piece in re.split("[,。;!?:]", claim)[:22]:
        if not 4 <= len(piece) <= 80:
            continue
        ranks = index.rank(piece)
        cited = ranks.top(index.cited)
        alternative = ranks.top(index.context)
        if not alternative or alternative.longest < 3:
            continue
        if alternative.ratio(ranks.total) < 0.55 or cited and cited.ratio(ranks.total) > 0.32:
            continue
        text = notes[alternative.turn]
        if QUOTE.search(text) and not QUOTE.search(piece):
            continue
        if baseline.REFERENCE.search(text) or baseline.REFERENCE.search(piece):
            continue
        phrase = surface(piece).text
        if any(phrase in index.windows[i].text for i in index.cited):
            continue
        strength = alternative.covered / max(1, len(phrase) - 1)
        if strength < 0.4:
            continue
        proof = [index.mark(alternative, "context")]
        if cited:
            proof.append(index.mark(cited, "contrast"))
        high = alternative.longest >= 5 and (
            strength >= 0.78 or (not cited and alternative.covered >= 6)
        )
        high = high or (
            not cited and alternative.longest >= 4 and strength > 0.58 and not WEAK.search(piece)
        )
        yield Evidence("outside", tuple(proof), 2 if high else 1)


def linked_entity(index, claim, notes):
    """Check the two objects of cooperation against the same source.
    Removing the only mention of one entity can invalidate this relation."""
    if not index.context or not re.search("合作|联动|协调|结合|共同|联合|协同|配合", claim):
        return
    for m in re.finditer(
        r"([一-鿿a-z]{2,16})(?:和|与|跟|同)([一-鿿a-z]{2,14}?)(合作|协同|共同|联动|结合|对接|签署|协作)",
        claim,
    ):
        name = m[2].strip("的")
        if len(name) < 3 or name in ("其他", "相关部门", "公司", "企业", "有关部门"):
            continue
        places = [k for k, v in enumerate(notes) if name in v]
        if len(places) != 1 or places[0] in index.cited:
            continue
        k = places[0]
        if any(
            re.search("双方|两家|对方|上述企业|相关企业|合作方|该公司|这两", notes[j])
            for j in index.cited
        ):
            continue
        if not any(m[1][-3:] in notes[j] for j in index.cited):
            continue
        yield Evidence(
            "question" if QUOTE.search(notes[k]) else "outside",
            (mark(index, k, "context", name),),
            2,
        )
    for j in sorted(index.context):
        original = notes[j]
        if not original.endswith("?"):
            continue
        # A label coined in a question is not by itself a partnership.
        for word in re.findall("[「“]([一-鿿a-z]{3,14})[」”]", original):
            if (
                word not in claim
                or QUOTE.search(claim)
                or any(word in notes[i] for i in index.cited)
            ):
                continue
            if re.search(re.escape(word) + r".{0,4}(?:合作|联合|结合|负责|协同)", claim):
                yield Evidence("question", (mark(index, j, "question", word),), 2)


# A slot is a grammatical position, not a particular department or name.
# Alternatives are extracted exclusively from the current meeting.
ACTION_HEAD = re.compile(
    "负责|承担|主办|承办|牵头|协助|提交|交付|安排|接收|主导|申请|批准|承诺|确认|同意|管理|核验|检查|验收|审批|组织|执行|跟进|提供|授权|领取|采购|协调|委托|支付|发布|制定|开发|投入|生产|投资|设计|建议|希望|反对|补充|解释|表示|强调|指出"
)
MODIFIERS = re.compile(
    r"(?:接下来|下一步|已经|目前|应该|正在|也将|明确|需要|主动|继续|曾经|未来|将会|会|已|再|将|先|拟|正|曾|也|还|来|则|才|要|去|来向){1,4}$"
)
INTERMEDIARY = re.compile(
    "对|从|为|给|与|和|受|请|在|通过|被|经|关于|需要|能够|希望|向|提议|邀请|以及|不仅|如果|安排|支持|强调|协助|认为"
)
ORG_END = re.compile(
    "人|主任|部门|处|部|委员会|公司|工厂|分部|分店|总监|团队|经理|小组|组|单位|厂商|机构|企业|客户|学校|供应商|主办方|方|负责人|中心|协会|银行|同事|集团|董事长|合作伙伴|门店|技术人员|园区"
)


def subjects(prefix, author, aliases):
    clean = MODIFIERS.sub("", prefix.strip())
    if clean in ("我", "我本人"):
        if author and author not in ("答复方", "提问方", "主持", "我们", "发言人"):
            return {author}
        return set()
    if clean in (
        "公司",
        "本公司",
        "我司",
        "企业",
        "集团",
        "我方",
        "团队",
        "政府",
        "平台",
        "用户",
        "人员",
        "我们",
        "大家",
        "领导",
        "他",
        "你",
        "对方",
        "全体",
    ):
        return set()
    if clean in aliases:
        return {aliases[clean]}
    if not 1 <= len(clean) <= 16 or INTERMEDIARY.search(clean):
        return set()
    if (
        len(clean) >= 2
        and ORG_END.search(clean)
        and any(m.end() == len(clean) for m in ORG_END.finditer(clean))
    ):
        return {clean}
    return set()


def frames(text, author, aliases):
    for piece in CLAUSE.split(text)[:40]:
        if QUOTE.search(piece) or "、" in piece[:9]:
            continue
        # A department name itself can contain a verb such as 采购. Prefer
        # the first predicate with a complete, identifiable subject.
        for match in ACTION_HEAD.finditer(piece):
            if match.start() > 16:
                break
            subject = subjects(piece[: match.start()], author, aliases)
            if not subject:
                continue
            activity = surface(piece[match.end() : match.end() + 46]).text
            if len(activity) >= 3:
                for who in subject:
                    yield who, match[0], activity
            break


def comparable(a, b):
    if a == b or (min(len(a), len(b)) > 1 and (a.endswith(b) or b.endswith(a))):
        return True
    if re.search("[a-z]$", a) or re.search("[a-z]$", b):
        return False
    return len(a) >= 3 and len(b) >= 3 and a[:2] == b[:2]


def kernels(part):
    return {part[k : k + 3] for k in range(len(part) - 2)}


def matching(index, claim, notes):
    """For an event, compare the best support with its actor and with all
    alternative actors. An explicit pair in another turn can defeat the veto.
    Adjacent turns are never promoted to evidence here."""
    if not ACTION_HEAD.search(claim):
        return
    aliases = baseline.aliases(index)
    requested = list(frames(claim, "", aliases))
    if not requested:
        return
    source = [
        (i, who, verb, event, kernels(event))
        for i in sorted(index.cited)
        for who, verb, event in frames(notes[i], index.speakers[i], aliases)
    ]
    for actor, action, target in requested[:12]:
        points = kernels(target)
        best, alternative = 0, None
        for j, who, verb, event, grams in source:
            if verb != action:
                continue
            shared = len(points & grams)
            if not shared:
                continue
            overlap = 2 * shared / (len(points) + len(grams))
            score = max(overlap, shared / max(1, len(points)))
            if comparable(who, actor):
                best = max(best, score)
            elif alternative is None or score > alternative[0]:
                alternative = (score, j, who, event)
        if not alternative or best >= 0.35:
            continue
        score, j, who, event = alternative
        if score < 0.75 or (len(points) < 2 and event != target):
            continue
        if actor in notes[j]:
            continue
        # Do not veto on a shared role or a bare organizational abbreviation.
        if actor not in index.speakers and not any(actor in t for t in notes):
            continue
        anchor = mark(index, j, "voice", who if who in notes[j] else action)
        proof = mark(index, j, "anchor", action + event[:5])
        yield Evidence("owner", (anchor, proof), 2)


def exclusive(index, claim, notes):
    """Counterfactual attribution. Remove a speaker and test whether distinctive
    runs of the sentence still survive only in a competing turn. Require two
    independent runs, not a single noun that the speaker may be asking about."""
    for n, (actor, phrase) in enumerate(baseline.introductions(index, claim)):
        if n >= 10:
            return
        own = {j for j, person in enumerate(index.speakers) if person == actor}
        if not own or not own & index.cited:
            continue
        said = "".join(notes[j] for j in sorted(own))
        if not said or actor in ("提问方", "主持人"):
            continue
        # Track the union of disjoint matching intervals for each participant.
        for clause in re.split("[,;。:!?]", phrase)[:10]:
            if len(clause) < 4 or QUOTE.search(clause) or baseline.DESCRIBES.search(clause):
                continue
            text = surface(clause).text
            if len(text) < 4:
                continue
            points = {}
            for offset in range(len(text) - 1):
                key = text[offset : offset + 2]
                occurrences = index.occurrences.get(key)
                if not occurrences or len(occurrences) > 4:
                    continue
                for j in occurrences:
                    if j not in own and not QUOTE.search(notes[j]):
                        points.setdefault(j, set()).update((offset, offset + 1))
            if not points:
                continue
            j, best = max(points.items(), key=lambda p: (len(p[1]), -p[0]))
            if len(best) < 4 or actor in notes[j]:
                continue
            attended = {
                i for p in range(len(text) - 1) if text[p : p + 2] in said for i in (p, p + 1)
            }
            absent = sorted(best - attended)
            if len(absent) < 4 or len(attended) >= 0.42 * len(text):
                continue
            r = index.rank(clause)
            other = r.top({j})
            if not other:
                continue
            different = (
                len(absent) >= 5
                and len(absent) / len(text) >= 0.42
                and (other.longest >= 4 or len(absent) > other.longest)
            )
            # A shared question/response label groups different anonymous
            # people. Do not infer an individual from such a label.
            if index.speakers[j] in ("", "提问方"):
                continue
            proof = [index.mark(other, "voice")]
            local = r.top(own)
            if local:
                proof.append(index.mark(local, "contrast"))
            yield Evidence("voice", tuple(proof), 2 if different else 1)


def reported(index, claim, notes):
    """Claims about external parties may be grounded only in a question or in
    narration. Check whether a reply assigns an action to the same named party."""
    for m in re.finditer(
        r"(?:(?<=^)|(?<=[。,:;]))([一-鿿a-z]{2,12}?)(?:明确|也|已)?("
        + SPEECH.pattern
        + r")([^,。;!?]{4,45})",
        claim,
    ):
        actor, verb, text = m.groups()
        if (
            actor
            in ("各方", "会议", "公司", "答复方", "提问方", "我们", "对方", "大家", "双方", "企业")
            or actor in baseline.aliases(index)
            or verb == "询问"
            or QUOTE.search(text)
        ):
            continue
        sources = {i for i, t in enumerate(notes) if actor in t}
        if len(sources) != 1:
            continue
        src = next(iter(sources))
        if not QUOTE.search(notes[src]) or not re.search(
            "部|局|协会|委员会|监管|法院|交易所|监会|政府", actor
        ):
            continue
        ranked = index.rank(text)
        other = ranked.top(index.cited - sources)
        if not baseline.usable(other) or other.ratio(ranked.total) < 0.55:
            continue
        provided = notes[other.turn]
        if (
            index.speakers[src] == "提问方"
            and index.speakers[other.turn] == "答复方"
            and re.search("本公司|我司|我们|本集团|公司将|公司会", provided)
            and actor not in provided
        ):
            yield Evidence(
                "voice", (mark(index, src, "question", actor), index.mark(other, "contrast")), 2
            )


def indirect(index, claim, notes):
    """An entity mentioned as the location of a project is not its initiator."""
    for m in re.finditer(
        r"(?:^|[。;])([一-鿿a-z]{2,8})(?:与|跟|和)([一-鿿a-z]{2,8})(?:合作|共同|联合)", claim
    ):
        x, y = m.groups()
        for j in sorted(index.cited):
            t = notes[j]
            name = t.find(x)
            if name < 1 or y not in t or t.count(x) != 1:
                continue
            if t[name - 1] not in "在到向赴至":
                continue
            if not re.search("在|那[边里]|这个地方|当地", t[: name + 14]):
                continue
            if any(x in notes[k] for k in index.cited - {j}):
                continue
            yield Evidence("owner", (mark(index, j, "contrast", x),), 2)


def borrowed_premise(index, claim, notes):
    """A proposal or a yes/no question can name both the agent and an
    activity. Require an asserted action before treating that as consent."""
    if QUOTE.search(claim) or WEAK.search(claim):
        return
    owners = baseline.aliases(index)
    for j in sorted(index.cited):
        line = notes[j]
        if not line.rstrip().endswith("?") or len(line) > 155:
            continue
        premise = CLAUSE.split(line.rstrip("?"))[-1]
        m = re.search(
            r"([^,。！？?]{1,15})(?:是否|能否|有无|愿不愿意|是不是|会不会)(?:同意|负责|愿意|承诺|已|会|考虑|要|继续|将)*([^,。？！?]{2,25})",
            premise,
        )
        if not m:
            continue
        actor = m[1].removeprefix("请问")
        remainder = m[2].removesuffix("吗")
        if len(remainder) < 2 or not (
            actor in owners or (len(actor) >= 2 and ORG_END.search(actor))
        ):
            continue
        if not re.search(
            re.escape(actor)
            + r"(?:已经|将|正式|已)?(?:承诺|同意|批准|负责|决定|确认|将|安排)(?:了|要)?"
            + re.escape(remainder),
            claim,
        ):
            continue
        if any(
            remainder in notes[k]
            or re.match("^(?:对|没问题|同意|是的|可以|支持|确定|批准|确认|赞同)", notes[k])
            for k in index.cited - {j}
        ):
            continue
        yield Evidence("question", (mark(index, j, "question", m[0]),), 2)


def observed(local, refs, statement):
    if len(local) < 2 or len(statement) > 800:
        return []
    index = Alignment([dict(t, text=t["text"].translate(CHARACTERS)) for t in local], refs)
    notes = [norm(t["text"]) for t in local]
    claim = norm(statement).strip()
    if len(index.cited) != len(refs) or any(claim in notes[i] for i in index.cited):
        return []
    if baseline.exact_report(index, claim) is True:
        return []
    result = list(collective(index, claim))
    for method in (
        matching,
        borrowed_premise,
        exclusive,
        reported,
        indirect,
        swapped,
        reassignment,
        named,
        activity_status,
        location,
        linked_entity,
    ):
        result.extend(method(index, claim, notes))
    return result


def explained(finding, local, refs, statement):
    """A speaker may give the same short reason again after the conclusion.
    Only downgrade that specific alert, never a reversed or withheld decision."""
    if not finding or finding[0] != "exchange_join":
        return False
    detail = finding[1]["route"]["detail"]
    if detail != WHY["bridge"][1]:
        return False
    proof = finding[1].get("review_evidence") or []
    if len(proof) != 2 or not all(p["cited"] for p in proof):
        return False
    rows = {t["id"]: t for t in local}
    x, y = proof
    if x["kind"] != "cause" or y["kind"] != "effect" or x["ref"] == y["ref"]:
        return False
    first, last = [rows[e["ref"]] for e in proof]
    who = first.get("speaker")
    if not who or who in ("答复方", "提问方") or who != last.get("speaker"):
        return False
    reason = norm(first["text"][x["start"] : x["end"]])
    if not 4 <= len(reason) <= 20 or not norm(statement).startswith(
        ("由于" + reason, "因为" + reason)
    ):
        return False
    # Require the actual following predicate to share content with the
    # same turn as the reason. Repetition alone cannot justify a new event.
    pair = norm(statement).split(",", 2)
    if len(pair) < 2 or WEAK.search(pair[1]):
        return False
    words = kernels(surface(pair[1]).text)
    source = surface(norm(first["text"])).text
    if sum(word in source for word in words) < 2:
        return False
    pattern = re.compile(r"(?:毕竟|由于|因为|原因是)(?:我们|本身|这边|我方)?" + re.escape(reason))
    return (
        sum(
            1
            for v in local
            if v["id"] in refs and v.get("speaker") == who and pattern.search(norm(v["text"]))
        )
        >= 2
    )


def assess(
    turns, positions, refs, claim, *, strict=False, balanced=False, earlier=None, trace=None
):
    """The previous boundary remains the default for all other inputs."""
    from meeting_agent.studio import path_review

    base = path_review.assess(
        turns, positions, refs, claim, strict=strict, balanced=balanced, earlier=earlier
    )
    if (
        len(turns) < 2
        or not 1 <= len(refs) <= 5
        or len(claim) > 800
        or len({turns[positions[k]].get("part") for k in refs}) != 1
    ):
        return base
    here = baseline.nearby(turns, positions, refs)
    if len(here) < 2:
        return base
    blocked = base and base[1]["route"]["action"] == "withhold"
    if blocked and (
        strict or earlier not in (None, "causal") or not explained(base, here, refs, claim)
    ):
        return base
    if trace is not None:
        trace.append("roles")
    leads = observed(here, refs, claim)
    if leads:
        strong = max(leads, key=lambda v: v.confidence)
        remove = strict or strong.confidence >= 2
        if remove or not (base or earlier):
            return strong.public("strict" if strict else "balanced" if balanced else "auto", remove)
    if blocked:
        base[1]["route"]["action"] = "remind"
        base[1]["route"]["detail"] = (
            "同一位发言人重复说明了这一理由。请对照它是否确实解释了相关结论。"
        )
    return base


def parallel(turns, positions, refs, claim):
    """Two affirmative, independently attributed declarations are not a
    correction by themselves. Require complete quoted sentences and keep
    an explicit warning. Do not apply this to draft decisions or actions."""
    if len(refs) != 2 or len(set(refs)) != 2 or len(claim) > 120:
        return None
    a, b = sorted((turns[positions[k]] for k in refs), key=lambda t: positions[t["id"]])
    if a.get("part") != b.get("part"):
        return None
    if any(not t.get("speaker") for t in (a, b)) or a["speaker"] == b["speaker"]:
        return None
    left, right = [t["text"].strip().rstrip("。") for t in (a, b)]
    if claim.strip().rstrip("。") not in (left, right):
        return None
    if any(
        re.search(
            "改|不再|纠正|更正|撤|取代|仅|只有|唯一|否认|另由|指定|代替|交由|先前|调整|转由|最终|最後|停止|取消|变更|原来|之前|由谁|[?？]",
            norm(v),
        )
        for v in (left, right)
    ):
        return None
    matches = [
        re.fullmatch(r"([一-鿿a-z]{1,9})负责([一-鿿a-z0-9]{3,80})", norm(v)) for v in (left, right)
    ]
    if not all(matches):
        return None
    first, second = matches
    if (
        first[1] == second[1]
        or first[2] != second[2]
        or any(
            not subjects(m[1], None, {norm(t["speaker"]): norm(t["speaker"])})
            for m, t in zip(matches, (a, b), strict=True)
        )
    ):
        return None
    if any(
        not ORG_END.search(m[1]) and m[1] != norm(t["speaker"])
        for m, t in zip(matches, (a, b), strict=True)
    ):
        return None
    if any(
        re.search(r"不|沒|没|未|只|无|除|或|若|须|应|要|暂|还|将|曾|原|其", m[1]) for m in matches
    ):
        return None
    return [
        {"ref": v["id"], "start": 0, "end": len(v["text"]), "kind": "voice", "cited": True}
        for v in (a, b)
    ]
