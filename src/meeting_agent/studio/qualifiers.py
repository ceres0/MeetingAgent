"""Project semantic operators onto the retained part of a paraphrase.

Features are independent of the author, issuer, generator and evidence ID.
They have no authority to accept a claim. The downstream scorer can abstain.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio.evidence_alignment import mapping, scan
from meeting_agent.studio.qualifier_weights import COEFFICIENTS, THRESHOLD

# These are equivalence classes used to represent a change of modality.
GROUPS = {
    "intent": "plan",
    "goal": "plan",
    "probable": "forecast",
    "outlook": "forecast",
    "future": "forecast",
    "bound": "bound",
    "estimate": "bound",
    "ability": "capacity",
}
EXPECTED = {"plan", "capacity", "forecast"}
QUANT = re.compile(r"[0-9]+(?:%|万|亿)?")
# Resolve elliptical equivalents near a projected predicate. A single
# character such as 能 in 性能 is not necessarily a modal verb.
UNITS = {
    "bound": r"(?:超|逾|约|达不到|将近|近|多于|少于|高于|低于|大于|小于)(?=\d)|\d+(?:[%万亿])?(?:上下|左右|余|多|以上|以内|以下)",
    "capacity": r"让|(?<![性职产智功节储动可体机技适])能(?![源力耗级效否])|支持|帮助|利于",
    "forecast": r"接下来|预计|预期|疑因|拟于|未来|此后|将来|今后|日后|或会|或可|可能|前景|展望",
    "plan": r"定位为|旨在|以期|促进|为了|推动|有意|力图|设想|考虑|争取|目标|希望|期望|用以|为此|以[提高扩加优完改实增降促确保]|计划|筹划|安排|打算",
    "voice": r"建议|提议|提到|希望|主张|倡议|呼吁|研讨|交流|讨论|审议|提出|认为|要求|应当|应|需要",
    "dependency": r"须|需|若|一旦|如|遇到|必须|才|时|前提|之后|等待|待",
}
RELATED = {k: re.compile(v) for k, v in UNITS.items()}
DATE = re.compile(r"(?:\d{2,4}年)?(?:\d{1,2}月)?\d{1,2}[日号]|(?:\d{2,4}年)?\d{1,2}月")
APPROX = re.compile(r"[零一二三四五六七八九十百千万亿0-9]+(?:多|余|左右|上下)")
PERIOD = re.compile(r"(近|最近|过去|未来|连续)([一二三四五六七八九十两0-9]+)(个月|周|年|天)")
WORKING_NAME = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]{1,15})[（(](暂定名|暂定名称|暂用名|暂定型号)")


def retained_scope(text, cue, tag, other, links):
    """Reject borrowed alignment from a noun after an omitted modifier."""
    suffix = text[tag.end : tag.right]
    if cue in {"预计", "预期", "拟于", "计划", "将于"}:
        when = DATE.match(suffix)
        if when and "的" in suffix[when.end() : when.end() + 7]:
            # The paraphrase might keep the report but omit both the
            # publication and its date. A retained date remains in scope.
            tail = suffix[when.end() :].split("的", 1)[0]
            if (
                not set(QUANT.findall(when[0])[-2:]) & set(QUANT.findall(other))
                and tail
                and tail not in other
            ):
                return False
    if cue in {"预期", "计划", "布局", "方案"} and suffix.startswith("的"):
        # Modifier-noun construction. Insist on retaining the governed
        # material before the nominalized cue, not just the noun after 的.
        return all(i in links for i in range(max(tag.left, tag.start - 2), tag.start))
    if cue in {"大概", "约", "大约"}:
        fuzzy = APPROX.search(suffix[:14])
        if fuzzy and fuzzy[0] in other:
            return False
    return True


@dataclass(frozen=True)
class Change:
    family: str
    cue: str
    feature: dict


def retained(t, links, forward):
    # Score the longest consecutive retained run, discounted by its
    # distance to the source operator. A donated subject alone is weak.
    step = 1 if forward else -1
    start = t.end if forward else t.start - 1
    end = min(start + 18, t.right) if forward else max(start - 12, t.left - 1)
    best = (0.0, None)
    previous = None
    run = 0
    for gap, i in enumerate(range(start, end, step)):
        p = links.get(i)
        run = (
            run + 1
            if p is not None and previous is not None and p - previous == step
            else int(p is not None)
        )
        previous = p
        if not run:
            continue
        weight = min(run / 3.0, 1.0) / (1 + 0.065 * (gap - run + 1))
        if weight > best[0]:
            best = (weight, p - step * (run - 1))
    return best


def frame(t, b, n, other, edges):
    around = [v for v in other if v.left <= n < v.right and abs(v.start - n) < 19]
    same = any(v.kind == t.kind for v in around)
    modes = {GROUPS.get(v.kind, v.kind) for v in around}
    left, right = edges[n]
    lo = max(left, n - 16)
    hi = min(right, n + 10)
    local = b[lo:hi]
    modes.update(k for k, v in RELATED.items() if v.search(local))
    return same, modes


def changes(source, claim, *, scoped=False):
    if len(source) > 600 or len(claim) > 800 or not source or not claim:
        return
    a, src = scan(source)
    edges = []
    b, dst = scan(claim, ranges=edges)
    if not a or not b or a == b or len(a) > 600 or len(b) > 800:
        return
    if not any(t.kind in GROUPS for t in src):
        return
    ab, _ = mapping(a, b)
    for t in src:
        if t.kind not in GROUPS or all(n in ab for n in range(t.start, t.end)):
            continue
        kind = GROUPS[t.kind]
        cue = a[t.start : t.end]
        if scoped and not retained_scope(a, cue, t, b, ab):
            continue
        if a[t.start : min(t.end + 2, t.right)] in b and t.right - t.end >= 2:
            continue
        x, i = retained(t, ab, False)
        y, j = retained(t, ab, True)
        if kind == "bound":
            numbers = QUANT.findall(a[max(t.left, t.start - 7) : min(t.right, t.end + 8)])
            if not any(num in b for num in numbers):
                continue
        pos = i if j is None or x > y and kind == "bound" else j
        if pos is None:
            continue
        same, modes = frame(t, b, pos, dst, edges)
        if same:
            continue
        equiv = kind in modes
        alternative = bool(modes & EXPECTED and kind in EXPECTED)
        direct = bool(modes & {"done", "current", "certain", "absolute"})
        indirect = bool(modes & {"voice", "dependency"})
        if scoped and kind == "bound":
            # A discourse condition does not preserve a missing bound.
            # Its marker can also be part of a noun such as 时间.
            indirect = False
        attach = max(y, x if kind == "bound" else 0.35 * x)
        connected = bool(i is not None and j is not None and 0 < j - i <= 4)
        if not attach:
            continue
        # Smooth the alignment signal when the operator survived in
        # another form. These are feature scales, not probabilities.
        agreement = 0.04 if equiv else 0.22 if alternative else 0.30 if indirect else 1.0
        stable = 1.0
        if t.kind in {"ability", "future"} and not direct:
            stable = 0.55
        value = attach * agreement * stable
        features = {
            "unqualified": value,
            "one": float(t.kind == "future" and len(cue) == 1) * value,
            "short": value * float(len(cue) == 1),
            "both": min(x, y) * agreement * stable,
            "join": connected * value,
            "introduced": direct * value,
            "role." + kind: value,
            "operator." + t.kind: value,
            "factual." + kind: value * direct,
            "connected." + kind: value * connected,
            "scoped." + kind: agreement * stable * min(x, y),
        }
        yield Change(kind, cue, features)


def pooled(items):
    f = {}
    for item in items:
        for k, v in item.feature.items():
            if v:
                f[k] = max(f.get(k, 0.0), v)
    return f


def features(source, claim):
    return pooled(changes(source, claim))


def margin(values):
    # A thresholded decision score. Never present it as a probability.
    return COEFFICIENTS["bias"] + sum(v * COEFFICIENTS.get(k, 0.0) for k, v in values.items())


def review_change(source, claim):
    if len(source) > 600 or len(claim) > 800 or source == claim:
        return None, None
    # Check direct specificity changes before estimating subtler edits.
    for match in PERIOD.finditer(claim):
        if match[0] in source:
            continue
        vague = match[1] + "几" + match[3]
        if source.count(vague) == 1 and len(PERIOD.findall(source)) == 0:
            p = source.index(vague)
            return "qualifier_period", [p, p + len(vague)]
    for m in WORKING_NAME.finditer(source):
        identifier = r"(?<![A-Za-z0-9_-])" + re.escape(m[1]) + r"(?![A-Za-z0-9_-])"
        if re.search(identifier, claim) and not re.search(r"暂|拟|待定|以.+为准", claim):
            return "qualifier_name", list(m.span(2))
    items = list(changes(source, claim, scoped=True))
    if not items or margin(pooled(items)) < THRESHOLD:
        return None, None
    # The most independently informative change is a pointer for review,
    # not an explanation of every possible problem in this statement.
    focus = max(items, key=lambda x: margin(x.feature))
    cue = focus.cue
    span = None
    if source.count(cue) == 1:
        start = source.index(cue)
        span = [start, start + len(cue)]
    return "qualifier_" + focus.family, span
