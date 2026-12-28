"""Align proposition endpoints before accepting a new relation.

We never use issuer IDs or model names. The finite lexicon labels predicate
families. Endpoints, direction, scope and support are derived for each input
independently. Evidence always points into the original turn.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from meeting_agent.studio.support_graph import align, view

RELATIONS = {
    "forward": "导致 造成 致使 引起 引发 使得 促使 带动 推动 促进 因此 从而 因而",
    "back": "归因于 得益于 受益于 源于 原因是 主要系 取决于",
    "prefix": "由于 因为 因",
    "action": "研发 开发 负责 推出 承接 取得 参与 提供 关注 组织 生产 赞助 投资 建设 布局 销售 采购 收购 达成 建成",
    "metric": "订单 合同 收入 产量 销量 占比 比重 份额 比例 规模 增速 销售额 市场占有率 产能 利润 现金流",
    "scope": "累计 新签 新接 新增 当期 上年同期 合并口径 国内 国产 细分 重大 主营 试点",
    "qualified": "拟于 计划 有望 预期 预计 拟将 拟 约为 大约",
}
KINDS = {v: k for k, s in RELATIONS.items() for v in s.split()}
PRED = re.compile("|".join(sorted(KINDS, key=lambda k: (-len(k), k))))
CAUSE = {"forward", "back", "prefix"}
RELATED = re.compile(
    r"原因为|影响|引致|原因|考虑到|受|根据|基于|随着|带来|驱动|主要系|所致|由于|带动|造成|导致|因而|得益于|归因于|源于|推动|使得|促进"
)
TENSE = re.compile(
    r"计划|准备|将|预计|预期|估计|拟(?!合)|处于|希望|未来|推进中|待|目标|考虑|或将|有望|打算|逐步|正在|力争"
)
FOCUS = re.compile(
    r"新增|新签|新接|增量|合并|其中|特定|主要|部分|累计|所属|限定|仅|个别|少数|本期|本年"
)
RANK = re.compile("唯一|最大|最早|第一|首座|首个|榜首|排名|登顶|领先|龙头|首位|首家")
VALUE = re.compile(r"\d+(?:\.\d+)?(?:[万亿千百]|%|元|片|台|件|吨|人|家|个|小时|天|月|日|年)")
DISTRIBUTION = re.compile("占比|比例|占有率|份额|比重|所占|销量占|收入占|销售占")
ACTUAL = re.compile(
    r"已|实现|达成|完成|增至|达到|落地|投产|开展|增长|上升|提高|推出|执行|生产|实施|提交"
)


@dataclass(frozen=True)
class Edge:
    channel: str
    kind: str
    start: int
    end: int
    evidence: int

    def span(self, src):
        return [src.where[self.start], src.where[self.end - 1] + 1]


def local(v, i, step, limit):
    for k in range(limit):
        p = i + k * step
        if not 0 <= p < len(v.text) or v.clause[p] != v.clause[i]:
            break
        yield p


def anchors(v, links, start, step):
    if not 0 <= start < len(v.text):
        return []
    spans = []
    last = None
    for p in local(v, start, step, 24):
        j = links[p]
        if j < 0:
            last = None
            continue
        if last is not None and j == last + step:
            spans[-1].append((p, j))
        else:
            spans.append([(p, j)])
        last = j
    return [
        sorted(x)
        for x in spans
        if len(x) >= 2 and re.search("[一-鿿a-z]", v.text[min(x)[0] : max(x)[0] + 1])
    ]


def unambiguous(a, b, s):
    word = b.text[s[0][0] : s[-1][0] + 1]
    return a.text.count(word) == b.text.count(word) == 1


def relation_links(a, b, indices):
    # Locate arguments independently; multiple occurrences cannot vote twice.
    for m in PRED.finditer(b.text):
        word = m[0]
        kind = KINDS[word]
        if kind not in CAUSE | {"action"}:
            continue
        if word == "因" and (
            m.start() and b.text[m.start() - 1] in "原基动" or b.text[m.end() :].startswith("素")
        ):
            continue
        if word == "因" and m.start() == 0:
            continue
        if b.clause[m.start()] != b.clause[m.end() - 1]:
            continue
        prev = anchors(b, indices, m.start() - 1, -1)
        nxt = anchors(b, indices, m.end(), 1)
        if not prev or not nxt:
            continue
        lhs = prev[0]
        rhs = nxt[0]
        if not unambiguous(a, b, lhs) or not unambiguous(a, b, rhs):
            continue
        left = lhs[-1][1]
        right = rhs[0][1]
        if right <= left or right - left > 88:
            continue
        gap = a.text[left + 1 : right]
        same = a.clause[left] == a.clause[right]
        distance = b.clause[rhs[0][0]] - b.clause[lhs[-1][0]]
        strength = len(lhs) + len(rhs)
        x = a.text[max(0, left - 12) : left + 1]
        if kind in CAUSE:
            if word in gap or RELATED.search(gap):
                continue
            # A different assertion in a nearby clause is not a license
            # to transfer its causal link to the two selected endpoints.
            if same or strength < 5:
                continue
            if word in {"推动", "促进", "带动"} and distance:
                continue
            if kind == "prefix" and distance:
                continue
            if (
                kind == "forward"
                and re.search("因|受|由于|基于|随着", x)
                and not re.search("增|降|升|变", x[-4:])
            ):
                continue
            if re.search(
                "随着|基于|本质是|既有|另因|带来|有赖于|奠定|得益",
                a.text[max(0, left - 21) : right + 10],
            ):
                continue
            strength_kind = (
                "cause"
                if word in {"导致", "造成", "致使", "促使", "使得", "引发", "引起"}
                else "link"
            )
            yield Edge(strength_kind, "C", lhs[0][1], rhs[-1][1] + 1, strength)
        elif word in a.text:
            # Does one object still belong to the named action?
            if word in gap or strength < 5 or same:
                continue
            if distance or b.text[lhs[-1][0] + 1 : rhs[0][0]] != word:
                continue
            rel = list(re.finditer(word, a.text))
            if len(rel) == 1:
                where = rel[0].start()
                if a.clause[where] != a.clause[left] or a.clause[where] != a.clause[right]:
                    yield Edge("actor", "T", lhs[0][1], rhs[-1][1] + 1, strength)


def source_links(a, b, indices):
    for m in PRED.finditer(a.text):
        w = m[0]
        role = KINDS[w]
        if role not in ("qualified", "scope", "metric"):
            continue
        if a.clause[m.start()] != a.clause[m.end() - 1]:
            continue
        if w in b.text:
            continue
        left = anchors(a, indices, m.start() - 1, -1)
        right = anchors(a, indices, m.end(), 1)
        if not left or not right:
            continue
        lhs, rhs = left[0], right[0]
        lo = lhs[-1][1]
        hi = rhs[0][1]
        if hi <= lo or hi - lo > 6:
            continue
        if a.clause[lhs[-1][0]] != a.clause[rhs[0][0]] or b.clause[lo] != b.clause[hi]:
            continue
        if not unambiguous(b, a, lhs) or not unambiguous(b, a, rhs):
            continue
        changed = a.text[lhs[-1][0] + 1 : rhs[0][0]]
        original = a.text[lhs[0][0] : rhs[-1][0] + 1]
        projected = b.text[max(0, lo - 9) : min(len(b.text), hi + 16)]
        extent = len(lhs) + len(rhs)
        if w in changed and len(changed) <= 10 and extent >= 5:
            if role == "qualified":
                if (
                    TENSE.search(projected)
                    or re.search("视|而定|安排|待定|根据", projected)
                    or w in ("约为", "大约")
                ):
                    continue
                if "计划" in changed and re.search(r"持股|股份|激励|规划", original):
                    continue
                if w == "拟" and re.search("模拟|虚拟", original):
                    continue
                yield Edge("force", "S", m.start(), m.end(), extent)
            if (
                w != "收入"
                and role == "metric"
                and len(changed) <= 6
                and hi - lo < 3
                and not DISTRIBUTION.search(projected)
            ):
                yield Edge("head", "S", m.start(), m.end(), extent)
            if role == "scope":
                if w in {"国内", "当期", "上年同期"} and not RANK.search(projected):
                    continue
                if FOCUS.search(projected) and w not in ("合并口径", "细分"):
                    continue
                if (
                    RANK.search(projected)
                    or DISTRIBUTION.search(projected)
                    or VALUE.search(projected)
                ):
                    yield Edge("extent", "S", m.start(), m.end(), extent)


REL = re.compile(
    "提供|出售|销售|供应|采购|收购|购买|持有|投资|引进|研发|生产|交付|委托|认证|建设|授权|服务|支持|管理|组织|参加|承担|负责|赞助|选择|批准|研究|运营|开展|开发|扩建|推出|调整"
)
SUBJECT = re.compile(
    r"(?:公司|子公司|部门|市场|行业|团队|客户|供应商|股东|企业|本部|集团|合作方|投资者|项目|平台|产品|工厂|品牌|机构|中心|公司方面|交易方)"
)
NARROW = re.compile(
    r"新签|新增|新接|主要|首批|部分|分部|细分|海外|国产|国内|特定|单一|合并口径|当年|部门|所属|增量|控股|子公司"
)
FIELD = re.compile(
    r"订单|合同|业务|公司|客户|产品|行业|市场|领域|产能|技术|投资|项目|机构|设备|销售|库存|股东|工程|渠道|服务|资金|收入"
)
OBJECTIVE = re.compile(
    "考虑|设想|尝试|研究|探索|计划|预期|目标|有望|意向|可以|致力于|将会|拟于|拟将|可能|筹备"
)
SOFT = re.compile(
    "拟|将|目标|期望|计划|暂|考虑|如果|若|试图|预计|争取|推动|有望|规划|明确表示|探索|持续|努力|或|意向|准备|希望|视情况"
)


def ownership(a, b):
    # A projected subject and predicate must belong to one support frame.
    # Passive or recipient-marked clauses use their own direction.
    for op in REL.finditer(b.text):
        verb = op[0]
        if a.text.count(verb) != 1 or b.text.count(verb) != 1:
            continue
        ai = a.text.index(verb)
        bi = op.start()
        if ai == 0 or bi == 0 or ai + 2 >= len(a.text) or bi + 2 >= len(b.text):
            continue
        if a.clause[ai - 1] != a.clause[ai] or b.clause[bi - 1] != b.clause[bi]:
            continue

        def context(v, p):
            return "".join(v.text[k] for k in local(v, p - 1, -1, 14))[::-1]

        x, y = context(a, ai), context(b, bi)
        if not x or not y or x == y or x in y or y in x:
            continue
        if re.search(r"被|由|受托|代理|配合|协助", x + y):
            continue
        for link in ("向", "给", "对", "为"):
            if x.count(link) != 1 or y.count(link) != 1:
                continue
            sender, receiver = x.split(link)
            subj, obj = y.split(link)
            if min(map(len, (sender, receiver, subj, obj))) < 2:
                continue
            if sender.endswith(obj) and subj.endswith(receiver) and obj != receiver:
                yield Edge("inversion", "T", ai - len(x), ai + 2, 2)
        # Require the incoming subject to be explicitly present in another
        # clause. Avoid interpreting an ambiguous, elided subject as a swap.
        if (
            len(y) <= 9
            and len(x) <= 12
            and len(y) >= 2
            and len(x) >= 2
            and re.search(
                "(?:部|组|办|处|方|厂|团队|公司|中心|集团|分行|企业|客户|机构|部门|事业部|供应商|品牌)$",
                x,
            )
            and re.search(
                "(?:部|组|办|处|方|厂|团队|公司|中心|集团|分行|企业|客户|机构|部门|事业部|供应商|品牌)$",
                y,
            )
            and not re.search("与|和|以及|通过|对|向|给|为", x + y)
            and a.text.count(y) == 1
            and a.clause[a.text.index(y)] != a.clause[ai]
            and a.text[ai + 2 : ai + 5] == b.text[bi + 2 : bi + 5]
            and len(a.text[ai + 2 : ai + 5]) == 3
        ):
            yield Edge("inversion", "T", ai - len(x), ai + 5, 5)
    # Two arguments surviving in the same turn are not sufficient.
    # Detect a local role exchange around a shared predicate.
    for p in REL.finditer(b.text):
        verb = p[0]
        if a.text.count(verb) != 1 or b.text.count(verb) != 1 or verb + "者" in a.text + b.text:
            continue
        x = a.text.index(verb)

        def neighbors(v, i, d):
            return (
                "".join(v.text[j] for j in local(v, i, d, 16))[::d] if 0 <= i < len(v.text) else ""
            )

        before, after = neighbors(a, x - 1, -1), neighbors(a, x + len(verb), 1)
        left, right = neighbors(b, p.start() - 1, -1), neighbors(b, p.end(), 1)
        if not left or not right or not before or not after:
            continue
        # Reverse attribution: exclusive left and right anchors swapped,
        # unless a passive or the direction of transfer also changed.
        if re.search("被|由|向|给|对|受|从|为", before + left):
            continue

        def side(source, opposite, target, excluded):
            return any(
                source[i : i + 2] in target and source[i : i + 2] not in opposite + excluded
                for i in range(len(source) - 1)
            )

        if side(before, after, right, left) and side(after, before, left, right):
            yield Edge(
                "swap",
                "T",
                max(0, x - len(before)),
                min(len(a.text), x + len(verb) + len(after)),
                2,
            )

    for p in SUBJECT.finditer(a.text):
        w = p[0]
        if w in b.text:
            continue
        tail = a.text[p.end() : p.end() + 16]
        v = REL.match(tail)
        if not v:
            continue
        suffix = tail[v.end() : v.end() + 3]
        phrase = v[0] + suffix
        if len(suffix) < 3 or a.text.count(phrase) != 1 or b.text.count(phrase) != 1:
            continue
        dest = b.text.index(phrase)
        heads = list(SUBJECT.finditer(b.text[max(0, dest - 8) : dest]))
        if heads and heads[-1][0] in a.text and heads[-1][0] != w:
            yield Edge("owner", "T", p.start(), p.end() + len(phrase), len(phrase))


def qualifier_gaps(a, b):
    for m in NARROW.finditer(a.text):
        if m[0] in b.text:
            continue
        head = FIELD.match(a.text, m.end())
        if head is None or head[0] not in b.text:
            continue
        tail = a.text[head.end() : head.end() + 12]
        j = b.text.index(head[0]) + len(head[0])
        if (
            len(tail) >= 3
            and b.text[j : j + 3] == tail[:3]
            and (DISTRIBUTION.search(tail) or RANK.search(tail) or VALUE.search(tail))
        ):
            yield Edge("basis", "S", m.start(), head.end(), 3)

    # An assertion and a future prospect cannot be interchanged around
    # an identical figure or an unchanged action with a shared object.
    for a1, b1, reverse in ((a, b, False), (b, a, True)):
        for m in OBJECTIVE.finditer(a1.text):
            if m[0] in b1.text:
                continue
            middle = (
                "".join(a1.text[i] for i in local(a1, m.end(), 1, 25))
                if m.end() < len(a1.text)
                else ""
            )
            if (
                len(middle) < 4
                or m[0] == "研究"
                and middle.startswith(("院", "所", "机构", "员", "中心"))
            ):
                continue
            blocks = SequenceMatcher(None, middle, b1.text, autojunk=False).get_matching_blocks()
            best = max(blocks, key=lambda x: x.size)
            word = middle[best.a : best.a + best.size]
            if len(word) < 4 or best.a > 5 or a1.text.count(word) != 1 or b1.text.count(word) != 1:
                continue
            dst = b1.text[max(0, best.b - 7) : best.b + len(word) + 4]
            if (
                SOFT.search(dst)
                or re.search("支持|有能力|能够|可以|有助于|有利于|能否|意在", dst)
                or not (ACTUAL.search(dst) or VALUE.search(word))
            ):
                continue
            if reverse and not re.search("实现|已|完成|增长|下降|上升|提高", dst):
                continue
            if reverse:
                yield Edge("reverse", "S", best.b, best.b + len(word), len(word))
            else:
                yield Edge("actual", "S", m.start(), m.end(), len(word))


def similar(a, b, n):
    return any(a[i : i + n] in b for i in range(len(a) - n + 1))


def metric_edges(a, b):
    """Match an observation once; compare its governing noun and interval."""
    for value in VALUE.finditer(a.text):
        token = value[0]
        if (
            token.endswith(("月", "年", "日"))
            or a.text.count(token) != 1
            or b.text.count(token) != 1
        ):
            continue
        i, j = value.start(), b.text.index(token)
        original = a.text[max(0, i - 26) : i]
        rewritten = b.text[max(0, j - 26) : j]
        old = original[-17:]
        new = rewritten[-17:]
        if (
            re.search("已实现|实际|达到|已完成|实现|达成|完成", old)
            and not TENSE.search(old)
            and re.search("预期|预计|目标|计划|有望|拟于", new)
        ):
            yield Edge("reverse", "S", i, value.end(), len(token))
        if not (token.endswith("%") and DISTRIBUTION.search(old + new)):
            continue
        if not similar(original, rewritten, 3):
            continue
        # Resolve a surviving statistical base. Only look within the
        # projected neighborhood; another occurrence is not evidence.
        for qualifier in re.finditer(
            "新增|新签|新接|合并口径|国产|细分|控股|核心|所属|分部|特定|当年|当期|累计|子公司",
            original,
        ):
            if qualifier[0] in b.text:
                continue
            k = i - len(original) + qualifier.start()
            if a.clause[k] != a.clause[i]:
                continue
            yield Edge("base", "S", k, value.end(), len(token))
        period = list(re.finditer(r"\d{4}年|[上下]半年|[一二三四]季度", original))
        if (
            period
            and period[-1][0] not in b.text
            and not re.search("当年|该年|报告期|同期|当期", rewritten)
        ):
            yield Edge(
                "period", "S", i - len(original) + period[-1].start(), value.end(), len(token)
            )


def link_conflicts(a, b):
    """Counterevidence: the same anchor belongs to a different local link."""
    # Detect the same two disjoint arguments used in reverse. Direction
    # markers change interpretation ("A 导致 B" and "B 源于 A" agree).

    def arrows(v):
        for m in PRED.finditer(v.text):
            if KINDS[m[0]] not in {"forward", "back"}:
                continue
            left = "".join(v.text[n] for n in local(v, m.start() - 1, -1, 15))[::-1]
            right = "".join(v.text[n] for n in local(v, m.end(), 1, 15))
            if min(len(left), len(right)) >= 3:
                yield m, ((left, right) if KINDS[m[0]] == "forward" else (right, left))

    # Too many competing endpoints cannot be bound reliably.
    old_arrows, new_arrows = list(arrows(a)), list(arrows(b))
    if len(old_arrows) * len(new_arrows) <= 64:
        for _, (ca, cb) in new_arrows:
            for other, (sa, sb) in old_arrows:
                if (
                    similar(sa, cb, 3)
                    and similar(sb, ca, 3)
                    and not similar(sa, ca, 2)
                    and not similar(sb, cb, 2)
                ):
                    yield Edge("backwards", "C", other.start(), other.end(), 6)
    for m in re.finditer(
        "推动|带动|促进|导致|引发|造成|致使|引起|影响|激励|关注|支持|提供|批准|负责|组织|参与|赞助|研发",
        b.text,
    ):
        label = m[0]
        if a.text.count(label) != 1 or b.text.count(label) != 1:
            continue
        old = a.text.index(label)
        if old == 0 or m.start() == 0 or old + len(label) == len(a.text) or m.end() == len(b.text):
            continue
        if a.clause[old - 1] != a.clause[old] or b.clause[m.start() - 1] != b.clause[m.start()]:
            continue

        def window(v, start, end):
            return (
                "".join(v.text[k] for k in local(v, start - 1, -1, 16))[::-1],
                "".join(v.text[k] for k in local(v, end, 1, 17)),
            )

        before, after = window(a, old, old + len(label))
        x, y = window(b, m.start(), m.end())

        # One endpoint is preserved, the other is now borrowed from outside
        # the original event. A mere omission is not a reassignment.
        def other(claim, original):
            return (
                len(original) >= 3
                and len(claim) >= 3
                and not similar(claim, original, 2)
                and similar(claim, a.text, 3)
            )

        changed = (similar(after, y, 2) and other(x, before)) or (
            similar(before, x, 2) and other(y, after)
        )
        if not changed:
            continue
        cause = KINDS.get(label) == "forward" or label == "影响"
        yield Edge(
            "redirection" if cause else "object",
            "C" if cause else "T",
            old - len(before),
            old + len(label) + len(after),
            len(label),
        )


def parallel_roles(a, b):
    """Two subjects, one recurring predicate, two distinct objects.

    A subject switch is supported only if the selected subject actually
    appears with that object. An unmentioned subject gives no negative vote.
    """

    def triples(v):
        for match in REL.finditer(v.text):
            i, j = match.span()
            left = "".join(v.text[n] for n in local(v, i - 1, -1, 12))[::-1]
            right = "".join(v.text[n] for n in local(v, j, 1, 12))
            if (
                not left
                or not right
                or v.clause[i - 1] != v.clause[j]
                or len(left) > 10
                or re.search("与|和|或|及|由|被|向|对|给|为|从|协助|共同", left)
            ):
                continue
            yield left, match[0], right, i - len(left)

    old = list(triples(a))
    for actor, verb, thing, _ in triples(b):
        group = [r for r in old if r[1] == verb]
        if len(group) != 2 or min(len(thing), len(actor)) < 2:
            continue
        for first, other in (group, group[::-1]):
            if (
                actor == first[0]
                and thing == other[2]
                and first[0] != other[0]
                and thing not in first[2]
                and first[2] not in thing
                and a.text.count(thing) == 1
                and a.text.count(actor) == 1
                and len(other[0]) >= 2
                and a.clause[first[3]] != a.clause[other[3]]
            ):
                yield Edge(
                    "parallel",
                    "T",
                    other[3],
                    other[3] + len(other[0] + verb + thing),
                    len(actor + thing),
                )


def bind(source, claim):
    if not (source and claim) or source == claim or len(source) > 600 or len(claim) > 800:
        return
    a, b = view(source), view(claim)
    if len(b.text) < 6 or a.text == b.text:
        return
    for edge in relation_links(a, b, align(b, a)):
        yield edge, edge.span(a)
    for edge in source_links(a, b, align(a, b)):
        yield edge, edge.span(a)

    for edge in parallel_roles(a, b):
        yield edge, edge.span(a)
    for edge in ownership(a, b):
        yield edge, edge.span(a)
    for edge in qualifier_gaps(a, b):
        yield edge, edge.span(a)
    for edge in metric_edges(a, b):
        yield edge, edge.span(a)
    for edge in link_conflicts(a, b):
        yield edge, edge.span(a)
