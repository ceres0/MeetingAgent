"""Require consecutive, attributable speech with one or more returning business speakers."""

import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import trio_speakers as old
from scripts.public_eval.summit_joint import CONTACT

PUBLICATION = re.compile(
    "全天候科技|凤凰网(?:科技|财经)?|硅星人|品驾|品玩|界面(?:新闻)?|雷峰网|第一财经|财联社|APPSO|中国汽车报|媒体|记者|主持人|问|提问|Q",
    re.I,
)
ONLY_TITLE = re.compile("院长|学者|教授|专家|理事|协会|研究员|主持人|副会长|副校长|主编|法律|记者")
JOB = re.compile(
    r"创业者|顾问|投资总监|工程师|董事长|董事总经理|创办人|合伙人|执行官|负责人|首席|总经理|创始人|创投|副总|总裁|CEO|CTO|CFO|COO|CIO|投资人|董事|合伙企业|总监|合创人|企业家|联合创办|副董事|技术主管|产品经理",
    re.I,
)
CLAIMED = old.base.BUSINESS
PICKUP = re.compile(
    "您刚才|你刚刚|刚才.{0,8}(?:说|提到)|接着|补充一下|回应一下|你说的|您说的|这么说|刚刚.{0,8}(?:说|提到)|刚说|接下来再|回到刚才|同意|是的[，。]|对[，。]|没错|确实是|就这个问题|关于这个问题|这个问题|我想补充|顺着|两位都|你的问题|那您|那你"
)


def generic(name):
    return bool(PUBLICATION.fullmatch(name) or old.general(name))


def identify(parts):
    labels, known, _ = old.identify(parts)
    counted = Counter(n for n, _ in labels.values())
    for n in counted:
        if generic(n):
            known.add(n)
    official = set()
    for name in sorted(known):
        if generic(name):
            continue
        for i, s in enumerate(parts):
            if i in labels and labels[i][0] == name:
                continue
            k = s.find(name)
            if k < 0:
                continue
            left = s[max(0, k - 25) : k]
            right = s[k + len(name) : k + len(name) + 24]
            if JOB.search(left + right) and not ONLY_TITLE.search(left[-5:] + right[:5]):
                official.add(name)
                break
    return labels, known, official


def discussion(row):
    # A publication or a question marker may cover several reporters.
    # Give each occurrence its own position, never an invented identity.
    replacements = {}
    result = []
    for i, (_, _, name, _) in enumerate(row):
        if not generic(name):
            replacements.setdefault(name, "发言人" + chr(65 + i))
    for i, (_, _, name, text) in enumerate(row):
        for n in sorted(replacements, key=lambda v: (-len(v), v)):
            text = text.replace(n, replacements[n])
        result.append([replacements.get(name, "提问" + chr(65 + i)), text])
    return result


def returns(row):
    labels = [v[2] for v in row]
    actual = set(n for n in labels if not generic(n))
    types = len(actual) + int(any(generic(n) for n in labels))
    return (
        types >= 2
        and (types >= 3 or len(row) >= 6)
        and any(labels.count(n) >= 2 for n in actual)
        and len({v for v in labels if generic(v)}) <= 1
        and all(a != b for a, b in pairwise(labels))
    )


def windows(parts, loss):
    labels, known, staff = identify(parts)
    if not staff or len(known) < 2 or not old.base.CORPORATE.search("".join(parts)):
        loss["no_roster"] += 1
        return
    if old.core.ambiguous([v for v in known if not generic(v)]):
        loss["ambiguous"] += 1
        return
    complete = old.complete(parts, labels, known, loss)
    for i in range(len(complete)):
        for n in range(8, 3, -1):
            row = complete[i : i + n]
            if len(row) != n or None in row or not returns(row):
                continue
            names = {v[2] for v in row}
            if staff.isdisjoint(names) or any(CONTACT.search(v[3]) for v in row):
                continue
            if any(
                generic(v[2]) and not (v[3].endswith(("？", "?")) or "请问" in v[3]) for v in row
            ):
                continue
            if sum(bool(CLAIMED.search(v[3])) for v in row) < 2:
                continue
            size = sum(len(v[3]) for v in row)
            if not 155 <= size <= 1600 or sum(len(q[3]) >= 12 for q in row) < 3:
                continue
            turns = discussion(row)
            if any(
                old.core.audit.flag(s)
                or len(s) > 1000
                or any(not generic(k) and k in s for k in known - names)
                for _, s in turns
            ):
                continue
            if sum(len(t) for _, t in turns) > 1600:
                continue
            loss["panel_window"] += 1
            yield (
                [1 + row[0][0], row[-1][1]],
                turns,
                "".join("q" if generic(q[2]) else "d" for q in row),
                {n for n in names if not generic(n)},
                set(),
            )
