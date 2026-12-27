"""A bounded representation of how a short paraphrase edits assertions.

The vocabulary groups equivalent expressions. No entry authorizes a verdict.
The same expression can belong to an omitted clause and have no effect.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from meeting_agent.studio.meaning import clean

# Each class is a semantic feature, not a list of rejection conditions.
CUES = {
    "outlook": "未来 今后 此后 后续 后期 下阶段 将来 今後 未來 下一阶段 远期 预期内 展望",
    "intent": "计划 规划 意向 拟于 拟定 拟 设想 打算 准备 准备好 考虑 方案 研究是否 正在研究 筹备 布局",
    "goal": "目标 希望 旨在 力争 争取 致力于 着力于 力求 期望 以期 愿景 争做 争当 是成为",
    "probable": "预计 预期 预估 估计 大概 有望 或将 有可能 可能 或许 恐怕 应该 也许 可望 视情况 料将",
    "ability": "可以 能够 有助于 有利于 有条件 有能力 可以达到 可",
    "bound": "最高可达 最多可达 最长可达 可达到 可达 不超过 至多 最长 最快 预计可达 最高 最多 上限 至少 不少于 最低 以上 以下 超过 以内 之内",
    "estimate": "左右 约为 大约 约 近似 接近 逾 余家 多家 余个 余名 多个",
    "limited": "仅限于 少数 部分 个别 特定 少部分 大部分 大多数 绝大多数 绝大部分 多数 其中 有些 一些 有的 多数情况下",
    "recurring": "往往 通常 一般来说 一般情况下 一贯 常常 较为 相对 有时 一定程度上 主要为 主要是",
    "conditional": "假如 如果 除非 只要 一旦 前提下 条件下 之后才 以后才 才能 方可 方能 通过后 完成后 若 须经 取决于",
    "pending": "尚未 尚无 还没有 未能 暂无 暂未 暂时没有 尚不确定 仍在 处于 正在进行 在建 试运行 试生产 筹建 正在推进",
    "proposal": "建议 提议 提案 倡议 呼吁 请求 主张 建议书",
    "opinion": "认为 觉得 我想 我看 我相信 看起来 据说 据悉 报道 报告显示 个人意见 推测",
    "subsidiary": "控股子公司 子公司 参股公司 旗下 下属 控股企业 分公司",
    "future": "将会 将于 即将 仍将 将 会在 今后将 未来将 下一步",
    "done": "已经 已经完成 已经实现 已达 已实现 已完成 已正式 成功实现 已 完成 实现了 提升了 增加了 取得了 开始了 实施了 上线了 得到 提高了 降低了 优化了 了",
    "certain": "明确 决定 拍板 批准 确定 承诺 确认 达成 通过了 一定会 肯定 必定 规定 必须 需要 确保 保证 一致同意",
    "current": "目前 当前 现在 现已 现阶段 现有 截至 截止 已经在 正在 正式",
    "absolute": "全部 所有 都是 完全 全面 一律 整体 全体 均为 均已 均有 确实 必然 唯一",
    "cause": "导致 造成 因为 因此 从而 由于 源于 归因于 得益于 因而 使得 致使 影响 带动",
    "says": "表示 指出 强调 声称 表明 透露 提到 明确表示 解释 提出 发布 宣布 通报",
    "negative": "没有 不会 无法 不能 不可 不同意 并未 从未 拒绝 不允许 禁止 否决 停止 取消",
}
GROUPS = (
    ("outlook", "future", "probable", "intent", "goal"),
    ("probable", "ability", "estimate", "bound"),
    ("intent", "proposal", "goal", "opinion"),
    ("pending", "negative"),
    ("done", "current", "certain"),
    ("limited", "recurring"),
)
FAMILY = {word: k for k, terms in CUES.items() for word in terms.split()}
SIGNAL = re.compile("|".join(re.escape(v) for v in sorted(FAMILY, key=lambda x: (-len(x), x))))
BREAK = re.compile(r"[。！？；!?;\n,]+")
WORD = re.compile(r"[一-鿿a-z0-9%]")
FOLD = str.maketrans(
    "預擬慮圖夠顧業據職價則細優後務滿總級師還實劃向許險願響",
    "预拟虑图够顾业据职价则细优后务满总级师还实划向许险愿响",
)


def normalized(s):
    return clean(s).translate(FOLD)


@dataclass(frozen=True)
class Cue:
    kind: str
    start: int
    end: int
    left: int
    right: int


def scan(s):
    body = ""
    tags = []
    for piece in BREAK.split(normalized(s)):
        words = "".join(WORD.findall(piece))
        offset = len(body)
        for m in SIGNAL.finditer(words):
            word = m[0]
            if word == "拟" and (
                (m.start() and words[m.start() - 1] in "虚模草起比摹")
                or words[m.end() :].startswith(("合", "态", "人"))
            ):
                continue
            if word == "可" and (
                (m.start() > 0 and words[m.start() - 1] in "审核许认无是才方")
                or words[m.end() :].startswith(
                    ("靠", "信", "行性", "再生", "持续", "观", "用性", "控", "惜")
                )
            ):
                continue
            # A predicate after 可 is evidence too. Keep it available for alignment.
            end = m.end()
            if word.startswith("可") and len(word) > 1 and word not in ("可以", "可能", "可望"):
                end = m.start() + 1
            tags.append(
                Cue(FAMILY[word], offset + m.start(), offset + end, offset, offset + len(words))
            )
        body += words
    return body, tags


def mapping(a, b):
    matches = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    ab = {m.a + i: m.b + i for m in matches for i in range(m.size)}
    ba = {v: k for k, v in ab.items()}
    # Consecutive figures or predicates may move as a unit. A local
    # match must be unique on both sides and cannot borrow a used token.
    for i in range(len(a) - 2):
        if i in ab:
            continue
        triad = a[i : i + 3]
        j = b.find(triad)
        if j < 0 or j in ba or a.count(triad) != 1 or b.count(triad) != 1:
            continue
        if any(i + k in ab or j + k in ba for k in range(3)):
            continue
        while i < len(a) and j < len(b) and a[i] == b[j] and i not in ab and j not in ba:
            ab[i] = j
            ba[j] = i
            i += 1
            j += 1
    return ab, ba


def strength(t, at, side):
    # Weigh words near a qualifier more than distant shared topic words.
    indices = (
        range(t.end, min(t.end + 14, t.right))
        if side == "right"
        else range(t.start - 1, max(t.left - 1, t.start - 11), -1)
    )
    hits = [(i, at[j]) for i, j in enumerate(indices) if j in at]
    if not hits:
        return 0.0, []
    weight = sum(1 / (1 + i / 4) for i, _ in hits)
    magnitude = min(1.0, weight / 3.5)
    return magnitude, [pos for _, pos in hits]


def compatible(kind, other):
    return kind == other or any(kind in g and other in g for g in GROUPS)


def features(source, claim):
    """Document-independent numerical features. No names, IDs, model or scores."""
    a, left = scan(source)
    b, right = scan(claim)
    if not a or not b or len(a) > 600 or len(b) > 800:
        return {}
    forward, reverse = mapping(a, b)
    coverage = len(forward) / len(b)
    data = {
        "retention": coverage,
        "fraction": min(1.0, len(b) / len(a)),
        "novel": min(1.0, (len(b) - len(reverse)) / 10),
    }
    for start, (tags, opposite, index) in zip(
        ("drop", "add"), ((left, right, forward), (right, left, reverse)), strict=True
    ):
        for t in tags:
            before, lo = strength(t, index, "left")
            after, hi = strength(t, index, "right")
            context = hi[:5] + lo[:3]
            if not context:
                continue
            near = [
                q
                for q in opposite
                if any(q.left <= p < q.right and abs(p - q.start) < 16 for p in context)
            ]
            if any(q.kind == t.kind for q in near):
                continue
            # Suppress unchanged morphemes whose wider tokenization changed.
            if all(k in index for k in range(t.start, t.end)):
                continue
            weight = max(after, before * 0.60)
            if not hi and t.end < t.right - 2:
                weight *= 0.3
            if any(compatible(t.kind, q.kind) for q in near):
                weight *= 0.15
            feature = start + "." + t.kind
            data[feature] = max(data.get(feature, 0), weight)
            if start == "drop":
                if any(q.kind in ("done", "current", "certain", "absolute") for q in near):
                    data["strong." + t.kind] = max(data.get("strong." + t.kind, 0), weight)
                data["attached." + t.kind] = max(
                    data.get("attached." + t.kind, 0), min(after, before)
                )
    return data
