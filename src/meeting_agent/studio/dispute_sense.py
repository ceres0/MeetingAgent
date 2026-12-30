"""Recheck a potential grammatical false alarm without rewriting the user text."""

import re

from meeting_agent.studio import meaning

METHOD = re.compile(
    r"(?<![已没未获经予能准])通过"
    r"(?!了|的|后|前|时|与|或|此|该|这|[，。,、；;]|$|"
    r"[^，。；,;]{0,18}(?:审批|投票|评估|评审|审查|审核|审议|审定|验证|验收|考核|董事会|决议|议案|提案|申请|许可|检查|测试|考评|表决|认证|标准|立项|招标|安全|评选|复核|考查|审计))"
    r"(?=[^，,。;；]{2,64}(?:,|，|[（(]|实现|提高|达成|升级|带动|以|将|来|打|推动|促进|改|提|形成|使|为|支持|创造))"
)
AVOID = re.compile(r"避免(?!了|不了|不|未|无|没|发生)([^,。;，；]{2,20})")
SCOPE = re.compile("在([^,，。;；]{3,30}?)的?情况下")
PROTECTED = re.compile(
    "批准|授权|已获|已经|表决|同意|通过了|通过后|承诺|确定|必然|保证|达成|正式|否决|取消|拒绝|投票|已完成|交付|指派|决定|最终|如期|待审批|下周|明天|将于|确认|验收|执行|投入生产|提交|分配|采纳|终止|方案获"
)
ACTUAL = re.compile(
    "达成|完成了|达到了|已(?:经|有|实施|启动|落实|开始|获得|通过)|拒绝|顺利|成功|实现了|不会|一律|不得|没有|必须|禁止|不再"
)
HARD = re.compile(
    "除非|必须先|审批|核准|审查|尚未|未能|条件是|才允许|得到批准|表决|不同意|没有通过|未通过|不允许|不保证|指派|验收"
)
NEG = re.compile(r"(?:不要|不再|不至于|不希望|不想|不应|不会|不让|避免|防止)([^，。,;；]{2,50})")


def reformulate(issue, text, statements):
    if issue not in ("polarity", "modality", "condition"):
        return None
    claim = meaning.clean(text)
    if ACTUAL.search(claim) or any(HARD.search(s) for s in statements):
        return None
    if issue == "polarity":
        # Denying an event and wishing to avoid it are different. Only
        # compare the same undesirable outcome on both sides.
        match = AVOID.search(claim)
        if not match or PROTECTED.search(claim):
            return None
        words = meaning._features(match[1])
        if not any(
            len(meaning._features(x) & words) >= 2
            for t in statements
            for x in NEG.findall(meaning.clean(t))
        ):
            return None
        changed = AVOID.sub(r"不要\1", claim, count=1)
        form = "avoid"
    elif issue == "condition" and (match := SCOPE.search(claim)):
        start = match[1].removesuffix("的")
        shared = meaning.compact(start)
        # Allow a dropped intensifier, never a missing negative or an
        # extra promise. A separate decision has to be explicit in that source.
        commitments = set(PROTECTED.findall(claim))
        if not shared or not any(
            ("在" + shared + "的前提下") in meaning.compact(s).replace("完全", "")
            and commitments <= set(PROTECTED.findall(s))
            for s in statements
        ):
            return None
        changed = claim[: match.start()] + "如果" + start + "," + claim[match.end() :]
        form = "scope"
    else:
        if PROTECTED.search(claim):
            return None
        changed = METHOD.sub("借助", claim)
        form = "means"
    if (
        changed == claim
        or meaning.meaning_issue(changed, statements)
        or meaning.meaning_issue(changed, statements, direct=True)
    ):
        return None
    return form


# A remedy for association errors needs a directional witness. Independent
# mentions of two concepts in the same meeting do not suffice.
ACTION = re.compile(r"借助|通过|凭借|利用|采用|依靠|运用|依托")
RESULT = re.compile(
    r"提高|提升|实现|扩大|促进|增加|增长|加强|拓展|改善|降低|减少|保障|增强|优化|缩减|推动|改变|带来|助力|支持"
)
BRIDGE = re.compile(r"从而|因此|进而|有助于|以便|所以|为了|带来|使得|希望能|能够|才能")


def method_support(local, refs, text):
    # A normalized copy is used for matching. The pointer stays on the raw
    # cited sentence, including expressions of reservation.
    from meeting_agent.studio import participant_evidence as roles
    from meeting_agent.studio import premise_map

    claim = roles.norm(text)
    phrases = list(ACTION.finditer(claim))
    if (
        len(phrases) != 1
        or premise_map.CAUSE.search(claim)
        or premise_map.END.search(claim)
        or premise_map.STRONG.search(claim)
    ):
        return None
    piece = re.split("[。;?!]", claim[phrases[0].end() :], maxsplit=1)[0]
    effect = RESULT.search(piece)
    if not effect or effect.start() < 2:
        return None
    cause = premise_map.terms(piece[: effect.start()])
    benefit = premise_map.terms(piece[effect.end() :].split(",")[0])
    if not cause or len(benefit) < 2:
        return None
    for s in premise_map.segments(local, refs):
        if not s.ref or s.question or premise_map.NEG.search(s.text):
            continue
        for cue in BRIDGE.finditer(s.text):
            left = s.text[max(0, cue.start() - 36) : cue.start()]
            right = s.text[cue.end() : cue.end() + 42]
            if not ACTION.search(left) or not RESULT.search(right):
                continue
            words = premise_map.terms(left)
            result = premise_map.terms(right)
            if len(words & cause) >= len(cause) / 3 and len((result - words) & benefit) >= max(
                2, len(benefit) * 0.4
            ):
                return premise_map.point(local, s)
    return None


# Different speakers can elaborate on the same organization. Insist that
# the stated aim and a substantive part of the method are both present
# in ONE first-person answer, even when other answers contain more detail.
PROPOSE = re.compile("旨在|意在|目的是|以期|目的在于|目标是|希望借此")
INTENT = re.compile(
    "为了|目的是|希望|我们想|我们要|我们力争|目标是|力求|出发点|意在|目标在于|愿景|期待"
)
SPLIT = re.compile("、|以及|及其|和|并且|与")
GENERIC = re.compile("公司|小组|机构|企业|集团|部门|团队|平台|厂方|我们|一方|双方|各方")
CHANGE = re.compile(
    "放弃|停止|降低|减少|避免|抵制|否决|并非|不是为了|不再|改变目标|此前|反而|取消|拒绝|退出|终止|已经|实现了"
)
SCAFFOLD = re.compile(
    "未来|有望|助力|提升|提高|增加|加强|持续|确保|进一步|优化|增强|改善|行业|公司|企业|发展|推进|帮助"
)


def declared_goal(local, refs, text):
    from meeting_agent.studio import participant_evidence as roles
    from meeting_agent.studio import premise_map

    line = roles.norm(text)
    split = PROPOSE.split(line)
    if len(split) != 2 or CHANGE.search(line) or premise_map.ROLE.search(line):
        return None
    subject, target = split
    name = premise_map.owner_prefix(subject)
    if not name or GENERIC.fullmatch(name):
        return None
    firm = GENERIC.sub("", name)
    if len(firm) < 2 or len(firm) > 12:
        return None
    details = premise_map.terms(subject[len(name) :])
    parts = [premise_map.terms(SCAFFOLD.sub(" ", p)) for p in SPLIT.split(target)]
    if len(details) < 7 or not 1 <= len(parts) <= 4 or not all(parts):
        return None
    for unit in premise_map.segments(local, refs):
        if not unit.ref or unit.question or firm not in unit.text or "我们" not in unit.text:
            continue
        if not INTENT.search(unit.text) or CHANGE.search(unit.text):
            continue
        if len(unit.grams & details) < max(3, 0.2 * len(details)):
            continue
        # Compare the intent terms in order inside fragments that actually
        # express an intention. Permit inflection, never a missing conjunct.
        fragments = []
        prior = set()
        for part in unit.text.split(","):
            current = premise_map.terms(part)
            if INTENT.search(part):
                fragments.append(part)
                prior = current
            else:
                # An adjacent parallel clause can share the goal verb. Require
                # its repeated subject phrase before carrying the scope.
                if len(prior & current) >= max(4, len(current) * 0.45) and not re.search(
                    "但是|而是|不过|然而|反而|转向|并非", part
                ):
                    fragments.append(part)
                prior = set()
        if not fragments:
            continue
        retained = set().union(*(premise_map.terms(p) for p in fragments))
        if not all(retained & part for part in parts):
            continue
        goal = set().union(*parts)
        if len(retained & goal) < max(2, len(goal) / 4):
            continue
        chars = "".join(SCAFFOLD.sub("", p) for p in SPLIT.split(target))
        from meeting_agent.studio import claim_coverage

        wanted = claim_coverage.tokens(chars)
        content = claim_coverage.bitmap(claim_coverage.tokens("".join(fragments)))
        if len(wanted) < 4 or claim_coverage.runs(wanted, content) * 2 < len(wanted):
            continue
        return premise_map.point(local, unit)
    return None
