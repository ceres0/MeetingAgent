"""A common representation for provenance of spans and connections between them.

This extractor emits bounded scalar features and source offsets. It does
not decide whether an answer is safe, and never stores text or model output.
Only the short Chinese single-citation path uses it.
"""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass

BREAK = re.compile(r"[,;。!?\n：:]")
WORD = re.compile(r"[a-z0-9一-鿿%]")
# Map surface forms to aspects of a proposition. No term is an instruction
# to block. We learn how much an edit to each kind of link matters.
OPERATORS = {
    "cause": "因此 因而 因为 所以 导致 造成 源于 归因于 拉动 推动 带动 受益于 由于 引起 引发 促使 源自 得益于 影响 归功于 使得 反映 致使 依靠 依托 因 致 使",
    "means": "用于 通过 利用 借助 依靠 凭借 以便 从而 以此 实现 为了 旨在",
    "guard": "如果 只有 一旦 除非 前提 条件 才能 方可 有待 待 若",
    "party": "公司 集团 董事会 管理层 股东 企业 同行 行业 部门 机构 事业部 品牌 子公司 母公司 集团 分公司 客户 团队 合作伙伴 合作方 供应商 竞争对手 对方 我们 我方 公司方面 本人 我",
    "owner": "对于 关于 针对 由 受 将 向 为 给 从 与 及 和 其 所属 来自 包括 包含 涉及 拥有 主营 负责 提供 持有 参股 控股 面向 参与 组织 合作",
    "scope": "部分 局部 整体 单个 各项 主要 限于 仅 仅限 相应 一些 其中 某些 国内 全球 中国 国际 行业 全部 整体 核心 重点 所有 合计 累计 总体 唯一 都 均 总 各",
    "metric": "收入 营业 营收 净利润 归母 业绩 占比 占 份额 市场份额 比例 数量 增速 产量 销量 毛利率 订单 合同 规模 增长率 价格 成本 比重 利润 同比 环比",
    "time": "未来 截至 截止 期间 至今 上半年 下半年 去年 今年 上年 当年 本年 上季度 目前 现在 当前 明年 以来 年度 报告期 同期 年初 月底 当期 第一季度 一季度 二季度 三季度 四季度 过去 后续 近期",
    "potential": "或将 将会 可能 预计 有望 计划 力争 打算 尚未 有意 倾向 争取 拟 考虑 预测 目标 应该 应当 估计 可以 能够 将 致力于 正在 准备 可",
    "fact": "已经 已完成 已经完成 正式 确定 确认 通过 实现 完成 同意 承诺 已 决定 始终 继续 保持 启动 形成 成为 开始 持续 开展",
    "degree": "较大 较小 较多 重大 明显 一定 一般 大约 约 稳定 显著 全面 完全 逐步 超过 最大 最小 最高 最低 最 充分 较为 非常 增长 降低 下降 上升 提高 减少 增加 加快",
    "negative": "没有 并未 无法 未能 未 无 不再 不会 不得 不",
    "voice": "认为 预计 判断 表示 介绍 指出 感受 建议 希望 提出 说明 解释 可能",
}
KINDS = {s: k for k, v in OPERATORS.items() for s in v.split()}
MARKS = re.compile("|".join(sorted(KINDS, key=lambda w: (-len(w), w))))


@dataclass(frozen=True)
class View:
    text: str
    where: list
    clause: list
    tags: list


def view(text):
    letters = []
    where = []
    ids = []
    clause = 0
    for i, c in enumerate(text):
        for ch in unicodedata.normalize("NFKC", c).casefold():
            if BREAK.fullmatch(ch):
                clause += 1
            elif WORD.fullmatch(ch):
                letters.append(ch)
                where.append(i)
                ids.append(clause)
    s = "".join(letters)
    return View(
        s,
        where,
        ids,
        [
            (m.start(), m.end(), KINDS[m[0]])
            for m in MARKS.finditer(s)
            if ids[m.start()] == ids[m.end() - 1]
        ],
    )


def index(text):
    locations = defaultdict(list)
    for i in range(len(text) - 1):
        locations[text[i : i + 2]].append(i)
    return locations


def align(dst, src):
    # Assign each token independently by its most specific local match,
    # not a monotone sentence alignment. Reordered clauses remain alignable.
    positions = index(src.text)
    votes = [Counter() for _ in dst.text]
    for i in range(len(dst.text) - 1):
        if dst.clause[i] != dst.clause[i + 1]:
            continue
        candidates = positions[dst.text[i : i + 2]]
        if not candidates or len(candidates) > 10:
            continue
        for j in candidates:
            if src.clause[j] != src.clause[j + 1]:
                continue
            score = 1 / len(candidates)
            for step in (-1, 1):
                for gap in range(1, 9):
                    k = step * gap + int(step == 1)
                    if not (0 <= i + k < len(dst.text) and 0 <= j + k < len(src.text)):
                        break
                    if (
                        dst.text[i + k] != src.text[j + k]
                        or src.clause[j] != src.clause[j + k]
                        or dst.clause[i] != dst.clause[i + k]
                    ):
                        break
                    score += 2 / gap
            votes[i][j] += score
            votes[i + 1][j + 1] += score
    return [max(v, key=v.get) if v else -1 for v in votes]


def aspects(v):
    return Counter(k for _, _, k in v.tags)


def features(source, claim):
    if not source or not claim or len(source) > 600 or len(claim) > 800:
        return {}
    a, b = view(source), view(claim)
    if not a.text or not b.text or a.text == b.text:
        return {}
    pos = align(b, a)
    n = len(b.text)
    m = len(a.text)
    labeled = aspects(a)
    draft = aspects(b)
    result = {}

    def add(k, v=1.0):
        if v:
            result[k] = max(result.get(k, 0.0), min(1.0, float(v)))

    def bump(k, v=1.0):
        if v:
            result[k] = result.get(k, 0.0) + float(v)

    add("compression", 1 - n / max(n, m))
    add("retention", len(set(pos) - {-1}) / m)
    add("unlinked", pos.count(-1) / n)
    add("vocabulary", len(set(b.text) - set(a.text)) / max(len(set(b.text)), 1))
    add("clauses", len(set(b.clause)) / 7)
    add("removed_clauses", (len(set(a.clause)) - len(set(b.clause))) / 6)
    add("repetition", 1 - len(set(pos) - {-1}) / max(1, n - pos.count(-1)))
    for k in set(KINDS.values()):
        add("gone." + k, labeled[k] > 0 and not draft[k])
        add("novel." + k, draft[k] > 0 and not labeled[k])
        add("change." + k, abs(labeled[k] - draft[k]) / max(1, labeled[k] + draft[k]))
    # Arcs that are locally continuous in the claim should have support in
    # the source. Measure reattachment, crossing, gap and redirected edges.
    marked = defaultdict(set)
    for i, j, kind in b.tags:
        for k in range(max(0, i - 1), min(n, j + 1)):
            marked[k].add(kind)
        if all(q < 0 for q in pos[i:j]):
            add("unsupported." + kind)
        if i == 0:
            add("lead." + kind)
    previous = None
    clauses = defaultdict(Counter)
    for i, j in enumerate(pos):
        if j < 0:
            continue
        clauses[b.clause[i]][a.clause[j]] += 1
        if previous is not None:
            q = previous
            p = pos[q]
            gap = i - q - 1
            leap = j - p - 1
            if leap != gap:
                bridge = b.clause[i] == b.clause[q]
                kinds = set().union(*(marked[t] for t in range(q, i + 1)))
                flipped = leap < 0
                cross = a.clause[j] != a.clause[p]
                before = a.text[p + 1 : j] if not flipped else ""
                if bridge:
                    bump("joins", 4 / n)
                    add("skip", abs(leap) / 20)
                    add("insertion", gap / 6)
                    add("split", cross)
                    add("reversed", flipped)
                    bump("joins.cross", cross * 6 / n)
                    bump("joins.inverse", flipped * 6 / n)
                    add("novel_edge", cross and gap >= 1)
                    add("jump", abs(leap - gap) / max(8, m))
                    for kind in kinds:
                        add("cut." + kind, abs(leap - gap) / 8)
                        add("cross." + kind, cross)
                        add("flip." + kind, flipped)
                        add("added." + kind, gap / 3)
                    if not flipped:
                        for hit in MARKS.finditer(before):
                            typ = KINDS[hit[0]]
                            add("lost." + typ, 1 / (1 + gap))
                            add("inner." + typ, not cross)
                else:
                    add("new_boundary", not cross)
                    add("cross_order", flipped)
        previous = i
    for counts in clauses.values():
        total = sum(counts.values())
        add("mix", 1 - max(counts.values()) / total)
        add("sources", len(counts) / 6)
        bump("blend", int(len(counts) > 1) / max(len(clauses), 1))
    for size in (2, 3, 4, 6):
        found = sum(b.text[i : i + size] in a.text for i in range(max(n - size + 1, 0)))
        add(f"coverage.{size}", found / max(1, n - size + 1))
    add("digits", len(re.findall(r"\d+", b.text)) / 4)
    add("new_id", bool(set(re.findall("[a-z]{2,}", b.text)) - set(re.findall("[a-z]{2,}", a.text))))
    add("length", math.log1p(n) / 6)
    return {k: round(min(v, 1.0), 6) for k, v in result.items()}


def observation(s, t, edges):
    d = features(s, t)
    if edges:
        d["candidate"] = 1.0
    for edge, _ in edges:
        d["edge." + edge.channel] = 1.0
        d["aspect." + edge.kind] = 1.0
        d["mass"] = max(d.get("mass", 0), min(1.0, edge.evidence / 12))
    return d
