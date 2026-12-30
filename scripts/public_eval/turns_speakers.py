"""Take a single adjacent conversational window, with at least one real return."""

import re
from itertools import pairwise

from scripts.public_eval import anchor_speakers as base
from scripts.public_eval import round_speakers as previous
from scripts.public_eval import turns_articles

REPORTER = re.compile(
    "(?:" + previous.REPORTER.pattern + r"|(?:主持人|主持|记者)(?:[（(][一-龥·]{2,5}[）)])?"
    r"|媒体记者|问|Q|提问|雷峰网|雷锋网|极客公园|界面(?:新闻)?|InfoQ(?:中文站)?|AI科技评论|新智驾|雷峰网新智驾|甲子光年|创业邦研究中心|21世纪经济报道记者)",
    re.I,
)
HOSTED = re.compile(r"(?:主持人|主持|记者)[（(]([一-龥·]{2,5})[）)]")
MIXED = re.compile(
    r"(?:(?:^|[。！？!?…；;”」])\s*[^。！？，、,；;:：]{1,42}[：:])|(?:[（(][一-龥·]{2,5}[）)][：:])"
)
EDITORIAL = re.compile(
    r"^(?:编者按|注[：:]|图[：:]|问答环节|以下是|本文|责任编辑|原标题|来源|更多|声明)|[（(](?:笑|掌声|图|注|编者|整理)[)）]"
)
JOB = re.compile(
    "技术专家|算法专家|企业专家|咨询专家|工程师|架构师|核心开发者|技术总监|产品经理|研发经理|研发主管"
)
HEADER = re.compile(
    r"^(?:特点|难点|关键|方法|流程|技术|功能|特色|场景|目标|总结|背景|公司|团队|做法|做法一|含义|对比|经验|结果|方案|阶段|原因|影响|解决|收益|挑战|策略|价值|优点|缺点|不足|建议|作用|模式|说明|要求|主要方向|产品优势|环境|创新|提示|原理|图表|资料|解释|引用|备注|解决方案|答案|观点)$"
)
ambiguous = previous.ambiguous
parse = turns_articles.parse


def identify(parts):
    labels, names, people = previous.identify(parts)
    for label, _ in labels.values():
        if HEADER.fullmatch(label):
            names.discard(label)
            people.discard(label)
            continue
        if REPORTER.fullmatch(label):
            names.add(label)
            people.discard(label)
    for name in names - people:
        if REPORTER.fullmatch(name):
            continue
        for line in parts:
            if (i := line.find(name)) < 0 or line.startswith((name + "：", name + ":")):
                continue
            if JOB.search(line[max(0, i - 24) : i + len(name) + 22]):
                people.add(name)
                break
    return labels, names, people


def identity(label):
    if m := HOSTED.fullmatch(label):
        return m[1]
    if not REPORTER.fullmatch(label) and not previous.SHORT.fullmatch(label):
        return label
    return None


def identities(parts):
    return {base.sha(k.encode()) for label in identify(parts)[1] if (k := identity(label))}


def permitted(text):
    return (
        len(text) <= 800
        and previous.permitted(text)
        and not MIXED.search(text)
        and not EDITORIAL.search(text)
        and "发言人" not in text
    )


def render(turns):
    # Only replace identifiers of participants. In particular a reporter
    # signature 'Q' must not modify unrelated terms like SQL or quality.
    ids = {n: "发言人" + chr(65 + i) for i, n in enumerate(dict.fromkeys(x[2] for x in turns))}
    changes = {k: v for name, v in ids.items() if (k := identity(name))}
    out = []
    for _, _, name, words in turns:
        for raw in sorted(changes, key=lambda label: (-len(label), label)):
            words = words.replace(raw, changes[raw])
        out.append([ids[name], words])
    return out


def windows(parts):
    labels, names, people = identify(parts)
    if not people or not base.CORPORATE.search("".join(parts)):
        return
    ident = [k for label in names if (k := identity(label))]
    if len(ident) != len(set(ident)) or ambiguous(ident):
        return
    records = previous.turns(parts, labels, names)
    for i in range(len(records)):
        for w in range(8, 3, -1):
            row = records[i : i + w]
            if len(row) != w or None in row:
                continue
            labels_in_order = [s[2] for s in row]
            speakers = set(labels_in_order)
            if (
                not 2 <= len(speakers) < w
                or people.isdisjoint(speakers)
                or any(previous.SHORT.fullmatch(k) for k in speakers)
                or sum(bool(REPORTER.fullmatch(k)) for k in speakers) > 1
                or any(a == b for a, b in pairwise(labels_in_order))
                or not any(labels_in_order.count(k) > 1 and identity(k) for k in speakers)
            ):
                continue
            texts = [x[3] for x in row]
            if not (
                130 <= sum(map(len, texts)) <= 1420
                and all(permitted(s) for s in texts)
                and sum(bool(base.BUSINESS.search(s)) for s in texts) >= 2
                and sum(len(s) >= 12 for s in texts) >= 3
            ):
                continue
            remaining = [k for name in names - speakers if (k := identity(name))]
            clean = render(row)
            if any(
                previous.audit.flag(text) or text.count(s) > 1 or any(v in text for v in remaining)
                for s, text in clean
            ):
                continue
            yield [row[0][0] + 1, row[-1][1]], clean
