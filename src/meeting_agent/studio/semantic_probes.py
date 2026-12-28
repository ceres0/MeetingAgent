"""Verify selected edits against an alternative reading of their local context.

Each probe returns an observation with original offsets, not a decision.
"""

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

from meeting_agent.studio.claim_edges import REL
from meeting_agent.studio.edit_support import CAUSAL, INTENT, Change
from meeting_agent.studio.relation_safety import BOUNDARY

SPLIT = re.compile(r"[,，、。;；！!？?\n]")
QUANTITY = re.compile(
    r"(?<![0-9.])(?:\d+(?:\.\d+)?)(?:个百分点|万亿元|亿元|万元|万人|万家|个|倍|家|亿|万|元|%|台|吨|户|人|条|次|件|小时)"
)
ESTIMATE = re.compile(
    r"大约|约为?|预计约|接近|将近|近|大致|差不多|上下|左右|约在|余|大概|多|超过|超|逾|不低于|不超过"
)
PARTICIPANT = re.compile(
    r"管理层|管理团队|股东|员工|监管机构|部门|高管|银行|中心|投资者|分公司|子公司|母公司|公司|企业|客户|集团|销售商|生产商|供应商|合作方|行业|团队|甲方|乙方|用户"
)
DIRECT = re.compile(
    "导致|引发|引起|造成|致使|使得|促使|因而|因此|归因于|源于|得益于|受益于|推动|带动|受[^。；;]{2,28}影响"
)
SEQUENCE = re.compile(
    r"之后|以后|以来|同时|同期|相关|有关|相继|伴随|随后|与此同时|后(?=.{2,10}(?:增长|增加|下降|提高|上升))"
)
TIME = re.compile("当年|当季|本期|去年|今年|此前|截至|原本|以来|过去|曾经|上年同期")
POSSIBLE = re.compile(
    "拟于|预期|有望|预计|很可能|有可能|可能|有意|或将|计划|争取|规划|有待|力争|潜力|尚未|准备"
)
CONDITION = re.compile("如果|只要|只有|除非|一旦|若|条件下|情况下|前提下|前提是|假如|才能|方可")
OUTCOME = re.compile(
    "完成|已|投产|推出|增长|增加|下降|降低|提高|提升|实现|减少|存在|落地|上市|达成|成为|获得|启动|建立|持有|覆盖|风险|出现|推进|达到|改善"
)
DIRECTION = re.compile(
    "作为|通过|从|向|为|应|由|给|及|与|合作|或|支持|帮助|服务|代理|和|以及|共同|联合|配合|同"
)


def compact(text):
    # Keep decimal points and sentence boundaries. The original codepoint
    # index is the only coordinate passed to Studio.
    chars = []
    positions = []
    for i, c in enumerate(text):
        for token in unicodedata.normalize("NFKC", c).casefold():
            if not token.isspace():
                positions.append(i)
                chars.append(token)
    return "".join(chars), positions


def cut(text, m):
    return SPLIT.split(text[: m.start()])[-1][-24:], SPLIT.split(text[m.end() :], maxsplit=1)[0][
        :24
    ]


def common(x, y, size=3):
    return any(x[i : i + size] in y for i in range(len(x) - size + 1))


def signal(kind, lo, hi, indices, *features):
    return Change(
        kind, (indices[lo], indices[hi - 1] + 1), {"test." + k: 1.0 for k in features if k}
    )


def figures(s, t, idx):
    """Pair the same unit and quantity, independently of unrelated numbers."""

    def catalog(text):
        out = {}
        for match in QUANTITY.finditer(text):
            out.setdefault(match[0], []).append(match)
        return out

    x, y = catalog(s), catalog(t)
    for token in sorted(x.keys() & y.keys()):
        if len(x[token]) != len(y[token]):
            continue
        for a, b in zip(x[token], y[token], strict=True):
            left, right = cut(s, a)
            pre, post = cut(t, b)

            # The denominator may be a topic in the preceding clause.
            # Restrict it to this sentence and a matching exact percentage.
            prior = s[: a.start()]
            topic = re.search(
                r"(?:^|[。；;!?])(?:在)?([^,。；;!?]{3,22})中,([^,。；;!?]{2,22})$", prior
            )
            if (
                topic
                and token.endswith("%")
                and "占" in pre
                and "占" in left
                and common(left, pre)
                and not common(topic[1], t, 2)
                and not re.search("报告|过程|期间|情况|工作|进度|时间|推进", topic[1])
            ):
                yield signal("S", topic.start(1), a.end(), idx, "denominator")

            def approximate(prefix, suffix):
                return any(
                    q.end() == len(prefix)
                    for q in ESTIMATE.finditer(prefix)
                    if not prefix.endswith(("签约", "合约", "违约", "集约", "节约", "受约", "制约"))
                ) or ESTIMATE.match(suffix)

            if approximate(left, right) and not approximate(pre, post):
                if not re.search("±|大约|约为|左右|上下|余", pre + post) and not re.match(
                    "到|至|~|-|—", post
                ):
                    yield signal(
                        "S",
                        a.start() - min(2, len(left)),
                        a.end() + min(2, len(right)),
                        idx,
                        "precision",
                        "precision.same" if common(left, pre) else "",
                        "precision.all" if not re.search("约|左右|近|上下", t) else "",
                    )
            if (
                TIME.search(left)
                and not TIME.search(t)
                and common(left, pre)
                and not re.search(
                    "时|期间|报告期|半年|季度|月份|当时|原来|过去|上年|同比|环比", pre
                )
            ):
                yield signal("S", a.start() - len(left), a.end(), idx, "window")


def omitted_actor(s, t, idx):
    # The shared path includes the action's manner or instrument. The
    # original actor disappears and a different explicit actor inherits it.
    for m in re.finditer("通过|借助|利用|凭借|间接|直接|负责", s):
        left, right = cut(s, m)
        actors = list(PARTICIPANT.finditer(left))
        if not actors or actors[-1].end() != len(left):
            continue
        if not REL.search(right) or len(right) < 5:
            continue
        path = m[0] + right[:5]
        if s.count(path) != 1 or t.count(path) != 1:
            continue
        before = BOUNDARY.split(t[: t.index(path)])[-1]
        heads = list(PARTICIPANT.finditer(before))
        if (
            not heads
            or heads[-1][0] not in s
            or actors[-1][0] in before
            or len(before) - heads[-1].end() > 16
        ):
            continue
        if DIRECTION.search(before[heads[-1].end() :]):
            continue
        yield signal("T", m.start() - len(actors[-1][0]), m.end() + 5, idx, "inherit")


def owners(s, t, idx):
    yield from omitted_actor(s, t, idx)
    # Preserve the action and its object; compare the two candidate agents.
    # Explicit direction or cooperation can change which argument is active.
    counts = Counter(x[0] for x in REL.finditer(s))
    for m in REL.finditer(t):
        if counts[m[0]] != 1 or t.count(m[0]) != 1:
            continue
        q = re.search(m[0], s)
        lhs, rhs = cut(s, q)
        before, after = cut(t, m)
        if not common(rhs[:10], after[:10], 2) or not lhs or not before:
            continue
        original = list(PARTICIPANT.finditer(lhs))
        projected = list(PARTICIPANT.finditer(before))
        if not original or not projected:
            continue
        a, b = original[-1], projected[-1]
        if a[0] == b[0] or a[0] in before or b[0] not in s or a[0] in b[0] or b[0] in a[0]:
            continue
        if DIRECTION.search(lhs[a.end() :] + before[b.end() :]):
            continue
        yield signal(
            "T",
            q.start() - len(lhs) + a.start(),
            q.end() + min(len(rhs), 6),
            idx,
            "changed_role",
            "adjacent_role" if lhs.endswith(a[0]) and before.endswith(b[0]) else "",
            "role.same_object" if common(rhs[:10], after[:10], 4) else "",
        )


def causes(s, t, idx):
    has_link = CAUSAL.search(s) or re.search(
        "受益|归因|促进|来自|源于|取决|主要系|原因为|造成|拉动|带来|得益|驱动|促使|缘于|基于|助力|得以",
        s,
    )
    for m in DIRECT.finditer(t):
        a, b = cut(t, m)
        if m[0].startswith("受") and m[0].endswith("影响"):
            b = m[0][1:-2]
        a = re.split("是因为|因为|源于|由于|因|影响|导致|其中", a)[-1]
        if not a or not b:
            continue
        parts = []
        for part in (a, b):
            v = SequenceMatcher(None, part, s, autojunk=False).find_longest_match()
            if v.size < 2 or (
                s.count(s[v.b : v.b + v.size]) != 1 and not SEQUENCE.match(s[v.b + v.size :])
            ):
                break
            parts.append([v.b, v.b + v.size])
        if len(parts) != 2:
            continue
        (lo, mid), (other, hi) = sorted(parts)
        if mid > other or hi - lo > 100:
            continue
        original = s[lo:hi]
        weak = SEQUENCE.search(s[max(0, lo - 4) : hi + 4])
        if has_link and not (weak and not CAUSAL.search(original)):
            continue
        if re.search(
            "随着|随之|本质是|归功于|吸引|借助|帮助|来自|受益于", s[max(0, lo - 10) : hi + 6]
        ):
            continue
        yield signal(
            "C",
            lo,
            hi,
            idx,
            "causal",
            "temporal" if weak else "",
            "separate" if SPLIT.search(original) else "",
            "explicit" if m[0] not in {"推动", "带动"} else "",
        )


def modality(s, t, idx):
    """Check whether the scope of a removed guard still survives."""
    if INTENT.search(t) or POSSIBLE.search(t) or CONDITION.search(t):
        return
    for family, pattern in [("condition", CONDITION), ("outlook", POSSIBLE)]:
        for m in pattern.finditer(s):
            left, right = cut(s, m)
            if m[0] == "预期" and re.search("符合|达到|超过", left):
                continue
            if m[0] == "准备" and re.search("跌价|减值|坏账", left):
                continue
            if m[0] == "计划" and ("激励" in left or "持股" in left):
                continue
            if family == "condition":
                right = SPLIT.sub("", s[m.end() : m.end() + 25])
            context = left if m[0] == "潜力" else right
            if not context:
                continue
            v = SequenceMatcher(None, context, t, autojunk=False).find_longest_match()
            token = t[v.b : v.b + v.size]
            if v.size < 3 or v.a > 6 or s.count(token) != 1:
                continue
            zone = t[max(0, v.b - 6) : v.b + v.size + 5]
            yield signal(
                "C" if family == "condition" else "S",
                m.start(),
                m.end(),
                idx,
                family,
                "outcome" if OUTCOME.search(zone) else "",
                "governed" if v.size >= 5 and v.a <= 2 else "",
                "strength"
                if family == "outlook" and m[0] in ("预计", "可能", "有望", "潜力", "尚未")
                else "",
            )


def audit(source, claim, tasks):
    if not source or not claim or len(source) > 600 or len(claim) > 800:
        return
    src, idx = compact(source)
    dst = compact(claim)[0]
    if not dst or dst.strip("。") in [p.strip() for p in BOUNDARY.split(src)]:
        return
    for fn in tasks:
        yield from fn(src, dst, idx)
