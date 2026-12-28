"""Local counterfactual evidence. Align retained phrases on both sides of an edit.

The model sees changes to semantic classes and distances only. Entity names,
the claim, overlap strings, positions and source identifiers never become
coefficients. Offsets remain available separately for the reviewer.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import evidence_alignment as vocabulary
from meeting_agent.studio import support_graph as graph
from meeting_agent.studio.claim_edges import REL, SUBJECT

# Reuse the same ontology on both sides. For example, a future qualifier
# elsewhere in the sentence may govern another event.
LABELS = graph.KINDS | vocabulary.FAMILY
for family, terms in {
    "cause": "导致 造成 使得 引发 引起 导致了 致使 引致 归因于 导因 促使",
    "sequence": "自从 起初 期间 之后 之前 随后 同时 以来 当时 先后 起 原本 此前",
    "context": "相关 有关 随着 伴随",
    "condition": "前提 条件下 情况下 如果 除非 若 一旦 才能 以便 方可",
    "proportion": "占比 份额 比重 占有率 所占 占",
    "basis": "新增 新接 新签 累计 当期 归母 扣非 部分 分部 细分 国内 海外 每家 其中 同比 环比",
    "estimate": "近 约 约为 大约 余 左右 上下 大致",
    "action": "提供 投资 推出 合作 生产 经营 研发 持有 取得 建设 收购 负责 代理",
}.items():
    LABELS.update(dict.fromkeys(terms.split(), family))
TOKEN = re.compile("|".join(sorted(LABELS, key=lambda s: (-len(s), s))))
NUM = re.compile(r"\d+")
ROLE = {"party", "action", "subsidiary", "owner"}
LINK = {"cause", "condition", "context", "means", "sequence"}
MONEY = {"estimate", "bound", "proportion", "basis", "metric", "time"}
WEAK = {
    "goal",
    "intent",
    "probable",
    "future",
    "outlook",
    "ability",
    "potential",
    "pending",
    "conditional",
    "possible",
    "negative",
}
INTERNAL = re.compile(
    "研发|生产|建设|提供|交付|采购|负责|投资|持有|拥有|控股|承担|运营|参与|持股|属于"
)
CAUSAL = re.compile(
    "受.{0,14}影响|原因|由于|得益|引起|导致|因而|因为|所致|归因|造成|使得|促进|推动|驱动|影响|引发|从而|带来|带动|因此"
)
INTENT = re.compile(
    "可以|预计|将|拟|计划|可能|希望|有望|未来|力争|预期|目标|促进|有助于|致力于|旨在|潜力|预案|尝试|推进|规划|考虑|预估|视|若"
)
NUMERIC = re.compile(r"\d+(?:%|亿元|万元|人|户|倍|吨|元|家|万|亿|台|条|件|个|年|月|日)")


@dataclass(frozen=True)
class Change:
    topic: str
    span: tuple[int, int]
    features: dict[str, float]


def token_rows(v):
    return [
        (m[0], LABELS[m[0]], m.start(), m.end())
        for m in TOKEN.finditer(v.text)
        if v.clause[m.start()] == v.clause[m.end() - 1]
    ]


def flank(v, idx, p, step):
    # Find the nearest retained phrase and trace its original endpoint.
    for k in range(8):
        j = p + step * k
        if not 0 <= j < len(idx) or v.clause[p] != v.clause[j]:
            break
        if idx[j] < 0:
            continue
        n = 1
        while (
            0 <= j + step * n < len(idx)
            and v.clause[j + step * n] == v.clause[j]
            and idx[j + step * n] == idx[j] + step * n
            and n < 14
        ):
            n += 1
        if n >= 2:
            return idx[j], k, n
    return None


def marker(topic, v, lo, hi, features):
    return Change(topic, (v.where[lo], v.where[hi - 1] + 1), features)


def edits(src, dst):
    """Nominate missing or transplanted operators when a governed phrase survives."""
    a, b = graph.view(src), graph.view(dst)
    if not a.text or not b.text or a.text == b.text:
        return
    ts, tc = token_rows(a), token_rows(b)
    fwd = graph.align(a, b)
    rev = graph.align(b, a)
    for add, v, w, mapping, marks, others in (
        (False, a, b, fwd, ts, tc),
        (True, b, a, rev, tc, ts),
    ):
        for word, family, start, end in marks:
            if len(word) == 1 and word in "的其和为与及从向将可有是都总我":
                continue
            if add and family not in ROLE | LINK | {
                "done",
                "fact",
                "absolute",
                "certain",
                "current",
                "proportion",
                "degree",
            }:
                continue
            if not add and family not in MONEY | ROLE | LINK | WEAK | {
                "limited",
                "recurring",
                "fact",
                "degree",
                "says",
                "opinion",
            }:
                continue
            if word in w.text and v.text.count(word) <= w.text.count(word):
                continue
            left = flank(v, mapping, start - 1, -1)
            right = flank(v, mapping, end, 1)
            if not left and not right:
                continue
            if start and left and v.clause[start] != v.clause[start - 1]:
                left = None
            if end < len(v.text) and right and v.clause[end] != v.clause[end - 1]:
                right = None
            if not left and not right:
                continue
            x = left[0] if left else right[0]
            y = right[0] if right else x
            u, z = sorted([x, y])
            local = w.text[max(0, u - 10) : z + 11]
            same = any(g == family and i <= z + 6 and j >= u - 6 for _, g, i, j in others)
            if same:
                continue
            retained = [item for item in (left, right) if item]
            strength = sum(t[2] for t in retained)
            if strength < 3:
                continue
            topic = "T" if family in ROLE else "C" if family in LINK else "S"
            prefix = ("add." if add else "drop.") + family
            shared = bool(
                set(NUM.findall(v.text[max(0, start - 7) : end + 9])) & set(NUM.findall(local))
            )
            # The learner compares a surviving anchor or pair of anchors
            # with what sits between them in the other text.
            signs = {
                "joint": bool(left and right),
                "touch": any(q[1] == 0 for q in retained),
                "tight": bool(left and right and x < y <= x + 3),
                "close": min(q[1] for q in retained) <= 1,
                "same_clause": w.clause[x] == w.clause[y],
                "distinct": w.clause[x] != w.clause[y],
                "inverted": x > y,
                "number": shared,
                "quantity": shared and bool(NUMERIC.search(local)),
                "actual": bool(re.search("已|实现|取得|完成|上市|投产|落地", local)),
                "modal": bool(INTENT.search(local)),
                "cause": bool(CAUSAL.search(local)),
                "instead": bool(re.search("之后|以后|以来|此后|同时|有关|相关|期间", local)),
                "participant": bool(SUBJECT.search(local)),
                "different_owner": bool(SUBJECT.search(local) and INTERNAL.search(local)),
                "before_subject": bool(
                    right and right[1] <= 1 and INTERNAL.match(v.text[end : end + 4])
                ),
                "supported_elsewhere": word in w.text,
                "long": strength >= 6,
                "other_label": any(g == family for _, g, _, _ in others),
            }
            features = {prefix: 1.0}
            # Bundled features pool distinct lexical edits with a common
            # logical consequence, especially on short, non-numeric text.
            if (
                family in {"probable", "intent", "goal", "ability", "condition", "pending"}
                and not add
            ):
                features["modal.deleted"] = 1.0
                if not INTENT.search(local) and strength >= 5:
                    features["modal.no_substitute"] = 1.0
                    if not signs["other_label"] and min(t[1] for t in retained) <= 1:
                        features["modal.governed"] = 1.0
            if family == "cause" and add and not signs["cause"]:
                features["cause.inserted"] = 1.0
                if signs["instead"] or (signs["joint"] and not signs["same_clause"]):
                    features["cause.noncausal"] = 1.0
            if topic == "T" and signs["joint"] and signs["different_owner"]:
                features["role.changed"] = 1.0
            if family in MONEY and shared and not add and signs["quantity"] and signs["close"]:
                features["stat.deleted"] = 1.0
                if signs["joint"]:
                    features["stat.governed"] = 1.0
            for name, on in signs.items():
                if on:
                    features[prefix + "." + name] = 1.0
            if add:
                lo, hi = u, z + 1
                if u == z:
                    if right:
                        hi = min(len(a.text), u + right[2])
                    else:
                        lo = max(0, u - left[2] + 1)
            else:
                lo, hi = start, end
            yield marker(topic, a, lo, hi, features)
    # Encourage the model to distinguish unsupported recombination from
    # ordinary nominal shortening, regardless of the actor's exact name.
    for m in REL.finditer(b.text):
        if b.text.count(m[0]) != 1 or a.text.count(m[0]) != 1:
            continue
        old = a.text.index(m[0])
        now = m.start()
        for side in (-1, 1):
            lpos = old - 1 if side < 0 else old + len(m[0])
            rpos = now - 1 if side < 0 else m.end()
            near = flank(b, rev, rpos, side)
            if (
                not near
                or near[1] > 2
                or not 0 <= lpos < len(a.text)
                or b.clause[rpos] != b.clause[now]
                or a.clause[lpos] != a.clause[old]
            ):
                continue
            origin = near[0]
            if a.clause[origin] == a.clause[old]:
                continue
            x, y = sorted((origin, origin + side * (near[2] - 1)))
            anchor = a.text[x : y + 1]
            if a.text.count(anchor) != 1 or b.text.count(anchor) != 1:
                continue
            f = {"rebind": 1.0, ("rebind.agent" if side < 0 else "rebind.object"): 1.0}
            if SUBJECT.search(anchor):
                f["rebind.actor"] = 1.0
            if near[1] == 0:
                f["rebind.direct"] = 1.0
            if near[2] > 3:
                f["rebind.long"] = 1.0
            if a.clause[origin] < a.clause[old]:
                f["rebind.before"] = 1.0
            yield marker("T", a, min(x, old), max(y + 1, old + len(m[0])), f)


def flatten(changes):
    terms = {}
    for edit in changes:
        terms.update(edit.features)
    return terms


def identify(source, claim):
    if not source or not claim or len(source) > 600 or len(claim) > 800 or source == claim:
        return []
    return list(edits(source, claim))
