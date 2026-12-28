"""Test whether a deleted modifier still governs something in the draft.

Compare the evidence on either side of a retained anchor, including nearby
substitutes. Each test returns a candidate with a source span. It has no
authority to accept or reject an answer.
"""

import re
from difflib import SequenceMatcher

from meeting_agent.studio.edit_support import Change
from meeting_agent.studio.relation_safety import BOUNDARY
from meeting_agent.studio.semantic_probes import PARTICIPANT, SPLIT

# Markers can be at either end of an event. A long shared introduction
# alone is insufficient. Only count phrases local to the old scope.
QUALIFIERS = {
    "future": r"未来|今后|下一步|将来|后续将|未来将|今后将",
    "modal": r"可能|预计|预期|有望|或将|拟将|力争|计划|致力于|目标|希望|准备|尚待|尚未|有利于|有助于",
    "subset": r"其中的|部分|一些|少数|个别|仅有|只有|仅为|唯一|仅限|主要是|主要为|只能",
    "period": r"原本|此前|曾经|报告期内|当时|去年|上年|当年|过去|当季|上季度|前期|上半年|下半年",
    "condition": r"如果|如有|一旦|假如|只有在|若(?!干)|前提下|情况下|才能|方可",
    "affiliation": r"相关企业|关联企业|关联公司|下属企业|子公司|合作方|管理团队|合作伙伴|旗下|参股公司|分公司",
    "rank": r"之一|之列",
}
SUBSTITUTES = {
    "future": r"将|拟|未来|后续|今后|下一步|有望|愿景|目标|争取|力争|希望|致力|计划|预期|预计|推动|有意|继续|展望|力求|谋求|瞄准",
    "modal": r"有望|预计|预期|可能|希望|以期|旨在|有助|推动|努力|尝试|潜力|愿景|若|有利|可|力争|暂|待|拟|或|目标|争取|计划|安排|倾向|考虑|根据|尚未|没有|尚无|意向",
    "subset": r"主要|重点|部分|少数|多数|若干|有些|有的|一些|个别|仅|一定|其中|包括|相关|限于|只能|分批",
    "period": r"当时|曾|原本|此前|上年|去年|年月|先前|过去|近年|报告期|当年|前期|同比|环比|同期|(?:19|20)\d{2}年",
    "condition": r"如|若|视|根据|条件|才|方可|需|情况下|前提|一旦|待|合适|适时|择机|后再|取决于",
    "affiliation": r"子公司|控股|股东|下属|分公司|关联|相关企业|合作|其|旗下|参股|投资方",
    "rank": r"之一|之列|行列|一批|多家|前列|领先企业|头部|领先者|主要|多名",
}
CUE = re.compile("|".join("(?P<" + k + ">" + v + ")" for k, v in QUALIFIERS.items()))
COVER = {k: re.compile(v) for k, v in SUBSTITUTES.items()}
NON_ASSERTION = re.compile(
    "报告|披露|公告|阅读|联系|详见|详询|关注|合同约定|执行方案|优惠政策|预案|计划书|规划设计|会计|未来感|准备金|激励计划|持股计划|减值准备|跌价准备"
)
EVENT = re.compile(
    "增长|上升|下降|亏损|实现|发展|实施|提升|投入|预计|计划|推进|拥有|完成|推出|上市|投产|开拓|获得|为主|达成|回购|减资|建设|扩大|目标|成为|签署|开展|持有|具备|生产|运行|降低|改善|下降|贡献|来自|交易"
)
CATEGORY = re.compile(
    "客户|产品|业务|项目|行业|企业|市场|合同|股东|订单|门店|产能|供应商|收入|费用|渠道|设备|股份|服务|产线|团队|持股|员工|品牌|公司|资金|生产|用户|材料|销售|利润"
)
CAUSE = re.compile("导致|造成|因此|原因|促使|因为|使得|带来|推动|源于|带动|引发|影响|相关")
RANK = re.compile("最高|最好|首家|最大|最早|最强|最快|首位|第一|最重要|唯一|排名")


def paragraph(s, lo, hi):
    return SPLIT.split(s[:lo])[-1][-20:], SPLIT.split(s[hi:], maxsplit=1)[0][:26]


def project(s, t):
    if not CUE.search(s):
        return
    # Matches are computed anew per operator, so reordering independent
    # claims does not make their qualifiers disappear.
    for m in CUE.finditer(s):
        group = m.lastgroup
        if m[0] in t:
            continue
        left, right = paragraph(s, *m.span())
        if NON_ASSERTION.search(left[-6:] + m[0] + right[:7]):
            continue
        if m[0] == "准备" and left.endswith(("减值", "跌价", "坏账")):
            continue
        if m[0] == "部分" and (left.endswith(("大", "一", "组成", "成")) or right.startswith("是")):
            continue
        if m[0] == "目标" and right.startswith(("客户", "人群", "市场")):
            continue
        if group == "condition" and not right:
            right = BOUNDARY.split(s[m.end() :], maxsplit=1)[0].lstrip("，,")[:26]
        use_left = group == "rank"
        side = left[::-1] if use_left else right
        draft = t[::-1] if use_left else t
        if len(side) < 2:
            continue
        candidates = SequenceMatcher(None, side, draft, autojunk=False).get_matching_blocks()
        anchor = max(
            (b for b in candidates if b.size >= 2 and b.a <= 7),
            key=lambda b: b.size - min(b.a, 3) * 0.5,
            default=None,
        )
        if not anchor:
            continue
        token = side[anchor.a : anchor.a + anchor.size]
        if use_left:
            token = token[::-1]
        if not re.search("[一-鿿a-zA-Z]", token) or t.count(token) != 1 or s.count(token) > 2:
            continue
        i = t.index(token)
        j = i + len(token)
        near = t[max(0, i - 13) : j + 12]
        if COVER[group].search(near):
            continue
        # Test both interpretations of an omission. A self-contained
        # omitted event offers no evidence against the surviving phrase.
        same_event = EVENT.search(near)
        shared_category = CATEGORY.search(token)
        if not same_event and not shared_category and group not in ("rank", "condition"):
            continue
        before = t[max(0, i - 8) : i]
        bridge = bool(len(left) >= 2 and left[-2:] in before)
        flags = {
            "head": anchor.a <= 1,
            "survives": anchor.size >= 4,
            "long": anchor.size >= 6,
            "both": bridge,
            "category": bool(shared_category),
            "asserts": bool(same_event),
            "number": bool(re.search(r"\d", token)),
            "term": bool(PARTICIPANT.search(token)),
            "result": bool(re.search("实现|已|完成|形成|获得|达到|进入|确定|明显", near)),
            "comparison": bool(RANK.search(near)),
            "movement": bool(CAUSE.search(near)),
            "elsewhere": bool(COVER[group].search(t)),
            "soft": bool(re.search("探索|研究|推进|目标|考虑|布局|争取|努力|计划|将|愿景", near)),
            "adjacent": anchor.a == 0,
        }
        if group == "rank" and not flags["comparison"]:
            continue
        topic = {"affiliation": "T", "condition": "C"}.get(group, "S")
        evidence = {"project." + group: 1.0}
        for k, on in flags.items():
            if on:
                evidence["project." + group + "." + k] = 1.0
        if group == "affiliation" and (
            m[0].startswith(("关联", "相关")) and left and left[-2:] in t
        ):
            evidence["swap.affiliation"] = 1.0
        if group == "condition" and m[0] == "如有" and "披露" in near and "披露" in right + left:
            evidence["retained_predicate"] = 1.0
        if group in {"future", "period"} and token in t and (same_event or flags["movement"]):
            if re.search("未来|去年|以前|原本|此前|当年", m[0]) and not (
                flags["elsewhere"] or flags["soft"]
            ):
                evidence["lost_time"] = 1.0
        yield Change(topic, m.span(), evidence)


# A minimal change in a relation can move a participant or introduce
# causation, even if both endpoints are otherwise identical.
ROLE_LINK = re.compile("向|受|被|由|为|与|和|从|因|对|给|供|通过|委托|归属")
FRAME = re.compile(
    "签署|达成|提供|获得|持有|投产|订购|下单|供货|出资|发布|成立|投资|中标|采购|研发|收购|批准|提交|申报|负责|持股"
)
TIE = re.compile(
    "所属|下属|旗下|控股|相关企业|关联企业|子公司|合作方|客户|员工|股东|团队|部门|供应商"
)


def substitutions(source, claim):
    # Match both argument windows. Unaligned named entities or aliases
    # are not a license to make a new assertion.
    for m in ROLE_LINK.finditer(claim):
        p, q = paragraph(claim, *m.span())
        if len(q) < 4 or len(p) < 2:
            continue
        right = q[:6]
        if source.count(right) != 1:
            continue
        j = source.index(right)
        for step in (1, 2):
            if j < step + 2 or source[j - step - 2 : j - step] != p[-2:]:
                continue
            relation = source[j - step : j]
            if not ROLE_LINK.fullmatch(relation):
                continue
            old, new = relation, m[0]
            if new == "因" and old in {"向", "与", "和", "从", "给", "对", "供"}:
                yield Change("C", (j - step - 2, j + len(right)), {"swap.connector": 1.0})
            if (old, new) in {("向", "被"), ("由", "向"), ("被", "向"), ("向", "由"), ("与", "被")}:
                yield Change("T", (j - step - 2, j + len(right)), {"swap.connector": 1.0})
    for m in TIE.finditer(source):
        left, right = paragraph(source, *m.span())
        if len(left) < 2 or len(right) < 2 or m[0] in claim:
            continue
        action = FRAME.match(right)
        if (
            action
            and left[-2:] + action[0] in claim
            and source.count(action[0]) == claim.count(action[0]) == 1
            and not re.search(r"与|和|对|向|给|由|被|通过", left[-2:])
        ):
            yield Change("T", (m.start() - 2, m.end() + 2), {"swap.actor": 1.0})
