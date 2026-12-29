"""Constrain the evidence for the *same* proposition, attribution or purpose.

All matches are per request. Positions always come from the original text.
A question can locate an unanswered premise but cannot prove its answer.
"""

import re
from functools import lru_cache

from meeting_agent.studio import evidence_paths as paths
from meeting_agent.studio import exchange_check as link
from meeting_agent.studio import joint_evidence as joint
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio.turn_alignment import Alignment

SENTENCE = re.compile(r"[;。!?\n]")
CUT = joint.SEGMENT
ASSERTED = re.compile(
    r"旨在|以期|意在|为此|为了|为使|目的是|(?<!应)用于|从而|进而|得以|用以|目的在于|"
    r"以便|以(?=满足|保障|实现|改善|降低|提升|加强|提高|确保|推动|带动|促进|应对|支持)"
)
HARD = re.compile(
    ASSERTED.pattern
    + r"|导致|因此|因而|引发|带动|推动|据此|所以|致使|有助于|源于|得益于|促使|归因于|(?<!制)造成|使得"
)
NEW_SUBJECT = re.compile(
    r"(?:(?:这|此)(?:一)?(?:举措?|行动|措施|做法|安排|决定)|并?借此|并?以此|此后|并|来)$"
)
DISCOURSE = re.compile(r"分别|各自|同时|相互独立|另一方面|此外|另外")
ASKING = re.compile(
    r"(?:希望|建议|提议|提问|询问|投资者(?:希望|想|提)|想知道|提及|曾问|追问|担忧|担心|关心|关注|请教|是否|讨论|能否|[?？])"
)
LIMIT = re.compile(
    r"如果|假设|比如|例如|不一定|未必|可能|或者|尚未确认|未说明|并非|推测|有待|无法确定|缺乏证据"
)
NEG = re.compile(
    r"未能|尚未|不符|不具|没有|暂无|无法|不满足|未达到|未满足|未具备|不能|不符合|不存在|无权|不得|不予|未进行|未实施|未分配|不进行|不实施|不分配"
)
QUALIFIER = re.compile(
    r"假设|只要|如果|若(?!干)|除非|有望|不排除|可能|未必|暂缓|待定|预计|前提|经.{1,16}批准后|视.{1,8}而定"
)
BINDING = re.compile(
    r"属于|作为|受到|负责|拟由|受托|同意|决定|承诺|取消|批准|授权|一致|更正|代替|改为"
)
START = re.compile(
    r"^(?:(?:本公司|公司|我司|答复方|我们)(?:回应|介绍|表示|指出|提到|回复|方面)?|除此之外|同时|另外|并且|此外|以及|而且|其中|目前|已经|正在|计划|继续|积极|仍将|并|且|而|将|也|已|正|对|在|与|向)+"
)
COMPLETE = re.compile(
    r"已|曾|将|无|未|目前|现在|为|由|取得|提供|推出|认为|确认|明确|计划|增加|降低|保持|存在|实施|主要|积极|加强|开展|采取|负责|决定|通过|推进|开发|提高|表示|优化|提升|实现|采用|旨在|是"
)
SAME_TOPIC = re.compile(
    "为此|对此|这个原因|上一个问题|前面提|如前所述|上述|这是因为|正是|为了这个|此举|这个目的|延续|刚才|关系是|两者|相互|因此|所以|由此"
)
PROPOSED = re.compile(r"拟|将|计划|考虑|想要|未来|争取|力争|努力|目标|意在|希望|旨在|致力于|谋求")


FINISHED = re.compile(r"已(?:经)?(?!知|有计划)|完成|实现了|建成|落实了|通过了")
ONGOING = re.compile("正在|正处于|持续进行|仍在|在建|进行中")
DENIAL = re.compile(
    r"尚未|并未|没有|不能|不得|并非|未能|不(?:再|能|会|允许|考虑|存在|计划|涉及|具备)|未|暂(?:无|不)|否认|不存在|无权|无法"
)


def units(line):
    return [s.strip() for s in CUT.split(line) if s.strip()]


def material(line):
    return joint.words(line)


def alert(code, mode, detail, proof, *, release=False):
    return code, {
        "route": {
            "action": "remind" if release else "withhold",
            "mode": mode,
            "check": "joint",
            "detail": detail,
        },
        "review_evidence": proof,
    }


class Witness:
    """Enumerate distinct witnesses for every part before taking an action."""

    def __init__(self, turns, refs, text):
        self.line = roles.norm(text).strip()
        self.index = index = Alignment(
            [dict(t, text=t["text"].translate(roles.CHARACTERS)) for t in turns], refs
        )
        self.rows = [roles.norm(t["text"]) for t in turns]
        self.words = [material(t) for t in self.rows]
        self.questions = frozenset(
            j
            for j, t in enumerate(self.rows)
            if index.speakers[j] == "提问方"
            or (index.speakers[j] != "答复方" and t.strip().endswith("?"))
        )
        self.answers = set(range(len(turns))) - self.questions
        self.allowed = self.answers & index.cited
        self.rank = lru_cache(maxsize=88)(index.rank)
        self.supported = set().union(*(self.words[k] for k in self.allowed))
        self.agrees = any(
            re.match(
                r"^(?:您好[!,])?(?:是的|对的|确实|没错|同意|正是|赞同|可以|有的|对[,。!]|是[,。!])",
                self.rows[k],
            )
            for k in self.allowed
        )

    def evidence(self, query, scope=None):
        return self.rank(query).top(self.allowed if scope is None else scope)

    def origin(self, text, covered=0.5):
        """Require distinctive evidence in exactly one answer.

        Repeated or shared content is not proof of two separate origins.
        """
        bag = material(text)
        ranked = self.rank(text)
        m = ranked.top(self.allowed)
        if not m or m.longest < 4 or len(bag) < 3 or joint.share(bag, self.words[m.turn]) < covered:
            return None
        alternative = ranked.top(self.allowed - {m.turn})
        if alternative and alternative.weight > 0.61 * m.weight:
            return None
        return m

    def marks(self, x, y):
        return [self.index.mark(x, "cause"), self.index.mark(y, "effect")]

    def bridge(self, x, y, a, b):
        """Permit direct explanations, follow-up answers and shared reasons.

        An unrelated causal word in a different paragraph is insufficient.
        The question immediately before the second answer may itself refer
        to the first fact. In that case these are not independent responses.
        """
        left, right = material(x), material(y)
        left, right = left - right, right - left
        if min(len(left), len(right)) < 2:
            return True
        for j in sorted(self.answers):
            terms = self.words[j]
            if min(joint.share(left, terms), joint.share(right, terms)) >= 0.38:
                return True
        i, j = sorted((a.turn, b.turn))
        if self.index.speakers[i] == self.index.speakers[j] and self.index.speakers[i] != "答复方":
            return True
        if not self.index.speakers[i] or not self.index.speakers[j]:
            return True
        prior = left if i == a.turn else right
        for k in range(i + 1, j + 1):
            if SAME_TOPIC.search(self.rows[k]):
                return True
            if k in self.questions and joint.share(prior, self.words[k]) >= 0.30:
                return True
        if i + 1 == j and re.search(
            r"因为|所以|目的|原因|为什么|以便|就是为了|是的|没错", self.rows[j][:16]
        ):
            return True
        return False

    def certified(self, finding):
        """Retain a warning if each assertion survives removing all questions.

        No numeric, quotation, quantity, condition, revision or role veto can
        be reversed here. Only two kinds of multi-turn ambiguity qualify.
        """
        code, fields = finding
        if code not in {"exchange_position", "exchange_join"} or not self.allowed:
            return None
        text = self.line
        proof = fields.get("review_evidence", [])
        if not proof:
            return None
        if code == "exchange_join" and roles.explained(
            finding,
            self.index.turns,
            [self.index.turns[i]["id"] for i in sorted(self.index.cited)],
            text,
        ):
            return proof
        if (
            ASKING.search(text)
            or BINDING.search(text)
            or LIMIT.search(text)
            or re.search(
                r"[0-9%]|[“”「」]|各方|大家|一致|发言|提问方|当事方|双方|共同|仅|全部|全都", text
            )
            or not all(self.index.speakers[i] == "答复方" for i in self.allowed)
        ):
            return None
        cells = units(text)
        if not 1 <= len(cells) <= 8:
            return None
        # A separate case for a denied prerequisite. Both the denial and
        # the object must appear *together*, in a single answer.
        if code == "exchange_join":
            if grounded := self.denied(cells):
                return grounded
        pieces = []
        for cell in cells:
            core = START.sub("", cell)
            terms = material(core)
            hit = self.evidence(core)
            if not hit or len(terms) < 2:
                return None
            j = hit.turn
            source = self.rows[j]
            if joint.share(terms, self.words[j]) < 0.53:
                return None
            options = units(source)
            segment = max(options, key=lambda t: len(terms & material(t)), default="")
            if not segment:
                return None
            # New actors and predicate changes cannot be excused by topical overlap.
            if any(
                bool(p.search(cell)) != bool(p.search(segment))
                for p in (DENIAL, QUALIFIER, PROPOSED, FINISHED, ONGOING)
            ):
                return None
            if any(v not in segment for v in roles.SUBJECT.findall(core) if v != "公司"):
                return None
            if any(
                word not in source
                for word in re.findall(
                    r"增[加长]|下降|降低|提高|扩大|减少|完成|启动|拟|预计|终止|取消", cell
                )
            ):
                return None
            pieces.append(hit)
        if not all(m.longest >= 4 for m in pieces):
            return None
        if code == "exchange_join":
            # Co-presence alone is insufficient. An overt link, or the
            # actual words in the source, must ground the actual relation.
            if len({m.turn for m in pieces}) != 1:
                return None
            j = pieces[0].turn
            if text.strip("。") not in self.rows[j]:
                return None
        elif (
            HARD.search(text)
            or paths.LINK.search(text)
            or len({m.turn for m in pieces}) < 2
            or re.search(
                "为了|以便|致使|据此|表明|归功|缘于|代表|密切相关|因果|得出|促进|凭借|基于|联动|协同|二者|由此|因此",
                text,
            )
        ):
            return None
        if roles.observed(
            self.index.turns, [self.index.turns[i]["id"] for i in sorted(self.index.cited)], text
        ):
            return None
        return [
            self.index.mark(m) for m in (pieces[:1] + pieces[-1:] if len(pieces) > 1 else pieces)
        ]

    def denied(self, cells):
        """Test the same activity and the same currently unmet prerequisite.

        Repetition of a negative is not a licence to transfer it to a new
        activity or to turn a temporary limitation into a permanent ban.
        """
        if not 1 <= len(cells) <= 3 or re.search(
            "取消|推迟|之后|今后|未来|预计|将会|可望|绝对|永久|一直|从未|从来|仍可|完全|可能|计划|导致|前提是",
            self.line,
        ):
            return None
        gate = re.compile("资格|标准|条件|规定|门槛|限制|具备|符合|满足")
        denied = re.compile(
            r"(?:暂时|当前|暂|仍)?(?:未|没有|不(?:能|可|符合|具备|满足|足以|允许|会)?|无(?:法|权)?)"
        )
        required = [p for p in cells if gate.search(p) and denied.search(p)]
        if not required or not all(denied.search(p) for p in cells):
            return None

        def topics(s):
            return set(
                w
                for w in material(s)
                if not (
                    gate.search(w)
                    or denied.search(w)
                    or w
                    in {
                        "原因",
                        "由于",
                        "因此",
                        "满足",
                        "符合",
                        "具备",
                        "能够",
                        "达到",
                        "进行",
                        "实施",
                        "办理",
                        "因为",
                        "相关",
                    }
                )
            )

        for j in sorted(self.allowed):
            source = self.rows[j]
            if (
                not gate.search(source)
                or not denied.search(source)
                or re.search(r"如果|除非|撤回|可能|相反|例如|取消|改为|更正|假设|或者|即使", source)
            ):
                continue
            for unit in units(source):
                if not (gate.search(unit) and denied.search(unit)):
                    continue
                # The same action must survive separating the statement
                # into the restriction and the asserted consequence.
                shared = topics(unit).intersection(*(topics(p) for p in cells))
                if not shared or not any(
                    len(w) == 2 and re.fullmatch("[一-鿿]+", w) for w in shared
                ):
                    continue
                if not all(
                    len(topics(p) - self.words[j]) <= 3
                    and joint.share(topics(p), self.words[j]) >= 0.40
                    for p in cells
                ):
                    continue
                if any(
                    word not in source
                    for word in roles.SUBJECT.findall(self.line)
                    if word != "公司"
                ):
                    continue
                if len(cells) == 1 and self.line.strip("。") not in source:
                    continue
                if not any(re.search("条件|资格|门槛|标准", p) for p in (unit, *required)):
                    continue
                m = self.evidence(unit, {j})
                if m and m.longest >= 5:
                    return [self.index.mark(m)]
        return None

    def missing_answer(self):
        """An answer states a concrete action, while all citations ask about it."""
        if self.allowed or not self.questions or not self.answers or len(self.line) < 9:
            return None
        if ASKING.search(self.line) or LIMIT.search(self.line) or not COMPLETE.search(self.line):
            return None
        x = self.rank(self.line)
        a = x.top(self.index.cited)
        b = x.top(self.answers)
        if not b or b.longest < 4 or b.covered < 3:
            return None
        if not all(self.index.speakers[j] == "提问方" for j in self.index.cited):
            return None
        if self.index.speakers[b.turn] != "答复方":
            return None
        if any(not link.ASKED.search(self.rows[j]) for j in self.index.cited):
            return None
        # The question could include an asserted premise. Require an
        # independently located answer fragment missing from that premise.
        distinct = (material(self.line) & self.words[b.turn]) - set().union(
            *(self.words[j] for j in self.index.cited)
        )
        if len(distinct) < 3:
            return None
        first = min(self.index.cited)
        question = (
            self.index.mark(a, "question")
            if a
            else {
                "ref": self.index.turns[first]["id"],
                "start": 0,
                "end": min(32, len(self.index.turns[first]["text"])),
                "kind": "question",
                "cited": True,
            }
        )
        return [question, self.index.mark(b, "context")]

    def split(self, left, right, action, effect, op):
        """Look inside a long answer for separate, independent topics."""
        if (
            left.turn != right.turn
            or left.end > right.start
            or min(left.longest, right.longest) < 5
        ):
            return False
        if op not in {"旨在", "用以", "意在", "目的是", "因此", "从而", "所以", "导致", "以期"}:
            return False
        if (
            min(len(material(action) - material(effect)), len(material(effect) - material(action)))
            < 3
        ):
            return False
        k = left.turn
        raw = self.index.turns[k]["text"]
        between = roles.norm(raw[left.end : right.start])
        # Order the matches by the actual text. An explanation may start
        # before the action or after the effect, in either direction.
        piece = roles.norm(raw[max(0, left.start - 18) : right.end + 12])
        related = re.compile(
            r"因此|因为|因而|所以|为了|目的|目标|从而|因[素果]|导致|造成|有助|得益|使得|带动|进而|以此|为此|通过|由于|以便|源于|所致|为的是|原因|影响|有利|基于|旨在|意在|希望|驱动|得以|从而"
        )
        if related.search(piece) or SAME_TOPIC.search(piece):
            return False
        if k and re.search("原因|为何|目的|怎么做|如何|为什么|影响", self.rows[k - 1]):
            return False
        if any(
            j != k
            and min(
                joint.share(material(action), self.words[j]),
                joint.share(material(effect), self.words[j]),
            )
            >= 0.4
            for j in self.allowed
        ):
            return False
        # Strongest case is an actual topic reset. Two adjacent commas or
        # an enumeration of steps are insufficient on their own.
        return bool(
            re.search(
                r"(?:[;。]|,)(?:此外|另一方面|另外|其次|另有|至于|其[二三]|第[二三]|同时|还[有将]|二是|三是|与此无关)",
                between,
            )
        )

    def gap(self, head, tail, op):
        """Compare coverage before and after adding the claimed result.

        A contrast requires a specific action, an asserted connection, an
        outcome of substance, and no local paraphrase or explanation of it.
        """
        benefit = material(tail)
        if len(benefit) < 4 or op in {"用于", "用以", "为了", "以便", "为此", "为使"}:
            return None
        head_terms = material(head)
        action = self.evidence(head)
        if not action or action.longest < 4 or len(head_terms) < 4 or action.covered < 3:
            return None
        total = self.supported
        good = joint.share(head_terms, self.words[action.turn])
        known = joint.share(benefit, total)
        if known > 0.25 or good < 0.36 or good - known < 0.22:
            return None
        # An explicitly named purpose is stronger than an ordinary
        # compositional paraphrase. Do not penalise a bare application,
        # future plan, product name or time translation.
        if not re.search(r"旨在|意在|目的是|以期|从而|进而", op) and not (
            good >= 0.50 and known == 0 and op == "以"
        ):
            return None
        if any(
            x in tail
            for x in ("潜在", "可能", "有望", "应对", "例如", "等领域", "视情况", "不确定")
        ):
            return None
        if re.search(
            r"(?:本次|主要)?(?:目的|意图|用途|初衷|为何|为什么)",
            self.rows[action.turn - 1] if action.turn else "",
        ):
            return None
        # In a compound object, a shared noun alone can be enough to
        # explain a low lexical score. Inspect the part after the operator.
        witness = self.evidence(tail)
        if witness and witness.longest >= 4:
            return None
        if any(tail[:4] in self.rows[j] or tail[-4:] in self.rows[j] for j in self.allowed):
            return None
        return [self.index.mark(action, "anchor")]

    def joined(self):
        """An express link across separately numbered items is itself a claim."""
        if not re.search(
            "联动|协同效应|彼此促进|相互促进|二者.*(?:形成|共同|促进)|共同驱动", self.line
        ):
            return None
        if any(re.search("联动|协同|相互|共同|彼此|二者|两者", self.rows[j]) for j in self.allowed):
            return None
        if not all(self.index.speakers[k] == "答复方" for k in self.allowed):
            return None
        evidence = {}
        for phrase in re.split(r"[、,。;]|以及", self.line)[:24]:
            if found := self.origin(phrase):
                evidence.setdefault(found.turn, (phrase, found))
        if len(evidence) < 2:
            return None
        first, last = min(evidence), max(evidence)
        a, left = evidence[first]
        b, right = evidence[last]
        if self.bridge(a, b, left, right):
            return None
        return self.marks(left, right)

    def relations(self):
        """Strengthen a decision only when the missing relation can be located."""
        if not self.allowed:
            return
        if proof := self.joined():
            yield "coupling", proof
        if not HARD.search(self.line):
            return
        for paragraph in SENTENCE.split(self.line)[:16]:
            if LIMIT.search(paragraph) or re.search(
                r"问及|质疑|询问|能否|是否|想知道|[?？]", paragraph
            ):
                continue
            for m in list(HARD.finditer(paragraph))[:10]:
                before = paragraph[: m.start()].strip(" ,")
                after = paragraph[m.end() :].strip(" ,")
                # A comma can end an enumeration. Preserve both the last
                # coordinate and its head instead of merging their evidence.
                if not before or not after:
                    continue
                before = NEW_SUBJECT.sub("", before).rstrip(" ,")
                effect = after.split(",")[0][:74].removeprefix("促成").removeprefix("让")
                right = self.origin(effect)
                if len(material(effect)) < 2:
                    continue
                deliberate = bool(ASSERTED.fullmatch(m[0])) or m[0] == "以"
                if re.search(
                    r"(?:不|非|不一定|未能|并没有|未|不能|不以|无意|并非|或|仅仅|避免|并不以|难以|旨在|为了|需要|能否|应当|计划|或将|有望|可能)$",
                    before[-4:],
                ):
                    continue
                head = before.rsplit(",", 1)[-1][-92:]
                if DISCOURSE.match(head) and not deliberate:
                    continue
                if len(material(head)) < 3:
                    continue
                links = [head]
                if deliberate and "、" in head:
                    links += [v for v in re.split("、|以及", head) if len(v) >= 5][-5:]
                for action in links:
                    left = self.origin(action, 0.46)
                    if not left:
                        continue
                    if right and self.split(left, right, action, effect, m[0]):
                        yield "separate", self.marks(left, right)
                    if (
                        right
                        and right.turn != left.turn
                        and not self.bridge(action, effect, left, right)
                    ):
                        if min(left.longest, right.longest) >= 5 and (
                            deliberate
                            or m[0] not in {"推动", "有助于", "带动"}
                            or self.index.speakers[left.turn]
                            == self.index.speakers[right.turn]
                            == "答复方"
                        ):
                            yield "apart", self.marks(left, right)
                        continue
                    if not deliberate:
                        continue
                    # An explicit suggested goal belongs to the question until
                    # the speaker actually says so. A definite yes also counts.
                    terms = material(effect)
                    supported = self.supported
                    question = self.evidence(effect, self.questions)
                    if (
                        question
                        and question.longest >= 4
                        and question.covered >= 3
                        and joint.share(terms, self.words[question.turn]) >= 0.46
                        and joint.share(terms, supported) < 0.27
                        and not self.agrees
                    ):
                        yield (
                            "premise",
                            [
                                self.index.mark(left, "anchor"),
                                self.index.mark(question, "question"),
                            ],
                        )
                    # Compare an inferred business purpose to the actual
                    # purpose of the same action. Mere low word overlap is
                    # insufficient: require a different positive witness.
                    if len(terms) < 4 or joint.share(terms, supported) > 0.24:
                        continue
                    source = self.rows[left.turn]
                    if any(joint.share(terms, self.words[j]) >= 0.35 for j in self.answers):
                        continue
                    for part in SENTENCE.split(source)[:28]:
                        if joint.share(material(action), material(part)) < 0.46:
                            continue
                        found = re.search(
                            r"(?:旨在|目的(?:是|在于)|目标是|用以|以便|为了|以期|意在|希望|从而|借此|以(?=提高|提升|降低|改善|减少|促进|满足|增强))([^,。;]{5,50})",
                            part,
                        )
                        if (
                            found
                            and len(material(found[1])) >= 3
                            and not (material(found[1]) & terms)
                        ):
                            alternative = self.evidence(found[1], {left.turn})
                            if (
                                alternative
                                and alternative.longest >= 5
                                and (alternative.start >= left.end or alternative.end <= left.start)
                            ):
                                yield "goal", self.marks(left, alternative)

                if deliberate and not self.agrees and (proof := self.gap(head, effect, m[0])):
                    yield "gap", proof

    def authorship(self, participants):
        for p in participants:
            if p.confidence >= 2 and p.kind in {"role", "passive", "question", "owner", "split"}:
                yield p
        # Compare evidence under an explicit named speaker to the same
        # assertion with the speaker restriction removed. Introductions
        # and unlabelled organizations are deliberately left unresolved.
        for i, (speaker, speech) in enumerate(link.introductions(self.index, self.line)):
            if i >= 8:
                return
            own = {j for j in self.allowed if self.index.speakers[j] == speaker}
            if not own or speaker in {"提问方", "答复方", "主持人", "主持"}:
                continue
            for cell in units(speech)[:8]:
                if (
                    len(cell) < 6
                    or ASKING.search(cell)
                    or re.search(
                        r"来自|介绍一下|自我介绍|任职|大家好|[你我]是|担任|他(?:们)?说", cell
                    )
                ):
                    continue
                best = self.origin(cell, 0.64)
                if not best or best.turn in own or best.longest < 6:
                    continue
                if not self.index.speakers[best.turn] or speaker in self.rows[best.turn]:
                    continue
                if re.search(r"自我介绍|大家好|我是|我们是", self.rows[best.turn][:36]):
                    continue
                if any(joint.share(material(cell), self.words[j]) >= 0.20 for j in own):
                    continue
                if not COMPLETE.search(cell) and not roles.ACTIVITY.search(cell):
                    continue
                yield roles.Evidence("voice", (self.index.mark(best, "voice"),), 2)


DETAILS = {
    "separate": "同一段答复中，这两件事分开陈述。请核对是否另外说明了目的或结果。",
    "coupling": "不同发言分别提到了这些行动，未找到共同作用的依据。请确认它们能否作为整体来写。",
    "gap": "原话可以定位到做法，但改述给它增加了具体目标或结果。请回看目标的出处。",
    "apart": "做法和目标分别出现在不同发言中。请确认发言人有没有把它们联系起来。",
    "premise": "这个目的出现在问题里，答复中没有找到相应确认。请核对目标是谁提出的。",
    "goal": "发言对这项行动另有目的说明。请核对改述中的目标是否也有依据。",
}


def review(local, refs, text, prior, *, enforce, strict=False, participants=None):
    if not (
        4 <= len(local) <= 25
        and 1 <= len(refs) <= 5
        and 4 <= len(text) <= 800
        and len(set(refs)) == len(refs)
        and set(refs) <= {v["id"] for v in local}
        and len({v.get("part") for v in local}) == 1
        and all(0 < len(t["text"]) <= 1000 for t in local)
        and sum(len(t["text"]) for t in local) <= 7200
    ):
        return prior
    blocked = prior and prior[1]["route"]["action"] == "withhold"
    if blocked and (strict or prior[0] not in {"exchange_position", "exchange_join"}):
        return prior
    if not blocked and not enforce:
        return prior
    w = Witness(local, refs, text)
    if blocked:
        proof = w.certified(prior)
        if not proof:
            return prior
        return alert(
            prior[0],
            "auto",
            "答复中另有具体依据，已保留本句。请逐项核对原话及所述联系。",
            proof,
            release=True,
        )
    if (
        any(w.line.strip(" 。") in w.rows[i] for i in w.allowed)
        or link.exact_report(w.index, w.line) is True
    ):
        return prior
    mode = "strict" if strict else "auto"
    if proof := w.missing_answer():
        return alert(
            "exchange_credit",
            mode,
            "当前只引用了问题。另有未引用的答复与这项做法相近，请核对后再引用。",
            proof,
        )
    cue = next(
        w.authorship(roles.observed(local, refs, text) if participants is None else participants),
        None,
    )
    if cue:
        return cue.public(mode, True)
    for kind, proof in w.relations():
        return alert("exchange_join", mode, DETAILS[kind], proof)
    return prior
