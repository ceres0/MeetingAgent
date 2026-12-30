"""Require a return within a continuous, multi-party, publisher-labelled discussion."""

import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import trio_articles
from scripts.public_eval import turns_speakers as prior
from scripts.public_eval.enterprise_archive import sha

base = prior.base
core = prior.previous
parse = trio_articles.parse
CREDIT = re.compile(r"(?:[（(](?:主持人?|对话主持|圆桌主持|嘉宾)[）)])$")
HOST = re.compile(r"(?:主持人?|圆桌主持|对话主持)(?:[（(]([一-龥·]{2,5})[）)]|([一-龥·]{2,5}))$")
MEDIA = re.compile(
    "虎嗅|虎嗅智库|澎湃新闻|投中网|新浪财经|新浪科技|第一财经|投资界|甲子光年|主持人|圆桌主持|提问方|现场提问"
)
ROLE = re.compile(
    r"顾问|投资总监|副秘书长|秘书长|工程师|董事长|创办人|院长|合伙人|执行官|负责人|首席|总经理|创始人|创投|副总|总裁|CEO|CTO|CFO|COO|CIO|副会长",
    re.I,
)
LEGAL = re.compile(
    "^(?:[一二三四五六七八九十]是|所以|因此|然后|换言之|综上|同时|比如说|举个例子|第一|第二|一方面|另一方面|有人说|比如|可以说|举例|方法|原因|如下|尤其|提问|答案|注释|嘉宾|主持嘉宾|资料|职务|时间|导语|各位|现场|我|他说|她说|我们|整理|问题|总结|你看|引言|核心|目标|目的|报道|责任编辑|观点|当时|再比如|最后|公司|主持嘉宾|举个例子)"
)
MAX_ONE = 1000
MAX_WINDOW = 1600


def label(name):
    if m := HOST.fullmatch(name):
        return m[1] or m[2]
    return CREDIT.sub("", name)


def general(name):
    return bool(MEDIA.fullmatch(name) or prior.REPORTER.fullmatch(name))


def identify(parts):
    labels = {i: (label(m[1]), m[2]) for i, s in enumerate(parts) if (m := core.HEAD.match(s))}
    count = Counter(v[0] for v in labels.values())
    known = set()
    professional = set()
    for n in count:
        if general(n):
            known.add(n)
            continue
        if (
            not core.PERSON.fullmatch(n)
            or core.INVALID.search(n)
            or base.LABELS.search(n)
            or prior.HEADER.fullmatch(n)
            or LEGAL.search(n)
            or core.SHORT.fullmatch(n)
        ):
            continue
        for i, s in enumerate(parts):
            if i in labels and labels[i][0] == n:
                continue
            pos = s.find(n)
            if pos >= 0 and ROLE.search(s[max(0, pos - 32) : pos + len(n) + 28]):
                professional.add(n)
                break
        if n in professional or count[n] >= 2:
            known.add(n)
    return labels, known, professional


def identities(parts):
    return {sha(n.encode()) for n in identify(parts)[1] if not general(n)}


def permitted(s):
    if not 1 <= len(s) <= MAX_ONE or len(base.PARTS.findall(s)) < min(3, len(s)):
        return False
    return bool(
        core.END.search(s)
        and base.BREAK not in s
        and "发言人" not in s
        and not any(
            rx.search(s)
            for rx in (
                base.HINT,
                base.NOISE,
                core.prior.SKIP,
                core.prior.VIOLATIONS,
                core.MEDIA,
                core.BOUNDARY,
                core.MIXED,
                prior.EDITORIAL,
                prior.MIXED,
            )
        )
        and not core.audit.flag(s)
    )


def complete(parts, labels, known, loss):
    result = []
    for i, j in pairwise(labels):
        name, lead = labels[i]
        tail = parts[i + 1 : j]
        body = lead + "".join(tail)
        error = None
        if name not in known or labels[j][0] not in known:
            error = "unverified"
        elif any(x == base.BREAK or not core.END.search(x) for x in tail) or (
            tail and lead and not core.END.search(lead)
        ):
            error = "gap"
        elif len(body) > MAX_ONE:
            error = "long_turn"
        elif not permitted(body):
            error = "content"
        if error:
            loss[error] += 1
            result.append(None)
        else:
            loss["complete"] += 1
            result.append((i, j, name, body))
    return result


def windows(parts, loss=None):
    if loss is None:
        loss = Counter()
    labels, names, people = identify(parts)
    if not people or len(names) < 3 or not base.CORPORATE.search("".join(parts)):
        loss["no_roster"] += 1
        return
    if core.ambiguous([n for n in names if not general(n)]):
        loss["ambiguous_roster"] += 1
        return
    records = complete(parts, labels, names, loss)
    for i in range(len(records)):
        for w in range(8, 3, -1):
            row = records[i : i + w]
            if len(row) != w or None in row:
                continue
            ls = [u[2] for u in row]
            speakers = set(ls)
            if (
                not 3 <= len(speakers) < w
                or people.isdisjoint(speakers)
                or sum(general(k) for k in speakers) > 1
                or any(general(k) and k != "主持人" and ls.count(k) > 1 for k in speakers)
                or any(a == b for a, b in pairwise(ls))
                or not any(ls.count(k) > 1 and (not general(k) or k == "主持人") for k in speakers)
            ):
                continue
            vals = [u[3] for u in row]
            if sum(map(len, vals)) > MAX_WINDOW:
                loss["long_window"] += 1
                continue
            if (
                sum(map(len, vals)) < 130
                or sum(bool(base.BUSINESS.search(v)) for v in vals) < 2
                or sum(len(s) >= 12 for s in vals) < 3
            ):
                continue
            clean = prior.render(row)
            remaining = [k for k in names - speakers if not general(k)]
            if any(
                core.audit.flag(s) or s.count(who) > 1 or any(k in s for k in remaining)
                for who, s in clean
            ):
                continue
            loss["eligible_window"] += 1
            yield [row[0][0] + 1, row[-1][1]], clean
