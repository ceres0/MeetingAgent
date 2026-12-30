"""Keep whole consecutive questions, with each response signed by a listed executive."""

import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import trio_speakers as prior
from scripts.public_eval.enterprise_archive import sha

EXECUTIVE = re.compile(
    r"CEO|CFO|CTO|COO|总经理|董事|总裁|首席|主席|运营官|创始人|财务官|高管|管理层", re.I
)
LISTED = re.compile("电话会议|电话会|业绩会|财报会|分析师会|发布会|投资者交流")
LABEL = re.compile(r"[一-龥·]{2,10}|[a-zA-Z][a-zA-Z·.]{2,40}")
QUESTION = re.compile(r"^[^：:，。？?]{1,28}?分析师([^：:，。？?]{2,60})$")
ISSUER = re.compile(
    "腾讯音乐|腾讯|阿里巴巴|阿里|百度|美团|京东|小米|网易|拼多多|小鹏|理想|蔚来|哔哩哔哩|B站|携程|虎牙|趣店|快手|爱奇艺|好未来|搜狗|趣头条|搜狐|凤凰新媒体|金山软件"
)
BREAK = prior.base.BREAK
HEAD = prior.core.HEAD


def issuer(title):
    m = ISSUER.search(re.split("[：:]", title, maxsplit=1)[0])
    if not m:
        return None
    return {"B站": "哔哩哔哩", "阿里": "阿里巴巴"}.get(m[0], m[0])


def analyst(label):
    m = QUESTION.fullmatch(label)
    if not m or label.startswith(("以下", "下面", "各位", "本次", "其他", "首先")):
        return None
    ident = m[1]
    if ident in ("提问", "问答", "问题", "问答环节", "提问环节", "和投资者", "与投资者"):
        return None
    # Prefer the explicit romanized name where the publisher supplies both.
    if result := re.fullmatch(r"[一-龥·]{2,15}[（(]([A-Za-z.·]{3,42})[）)]", ident):
        ident = result[1]
    return ident if LABEL.fullmatch(ident) else None


def identify(parts):
    positions = {i: (m[1], m[2]) for i, s in enumerate(parts) if (m := HEAD.match(s))}
    start = next((i for i, (n, _) in positions.items() if analyst(n)), len(parts))
    intro = [s for s in parts[: min(start, 12)] if EXECUTIVE.search(s) and LISTED.search(s)]
    managers = set()
    participants = {}
    for i, (n, body) in positions.items():
        name = n
        if i >= start:
            if asked := analyst(n):
                name = asked
                participants[i] = "q"
            elif (
                LABEL.fullmatch(n)
                and any(n in s for s in intro)
                and n not in ("高管", "董事长", "分析师", "管理层", "总经理")
            ):
                participants[i] = "a"
                managers.add(n)
        positions[i] = (name, body)
    return positions, participants, managers


def joined(parts, loss):
    labels, who, staff = identify(parts)
    names = {labels[j][0] for j in who}
    asked = {labels[i][0] for i, k in who.items() if k == "q"}
    if not staff or not asked or asked & staff or len(names) < 3:
        loss["insufficient_signatures"] += 1
        return
    # Every record needs a further *known* signature. A page footer
    # or an unrecognised speaker cannot close a supposedly complete turn.
    for a, b in pairwise(labels):
        name, head = labels[a]
        if a not in who or b not in who:
            yield None
            continue
        body = [head, *parts[a + 1 : b]]
        if not all(prior.core.END.search(x) and BREAK not in x for x in body):
            loss["incomplete"] += 1
            yield None
            continue
        merged = "".join(body)
        if not prior.permitted(merged) or any(s in merged for s in names):
            loss["mixed"] += 1
            yield None
            continue
        yield (a, b, name, merged, who[a], who[b])


def batches(parts, loss=None):
    if loss is None:
        loss = Counter()
    turns = list(joined(parts, loss))
    for start, first in enumerate(turns):
        if not first or first[4] != "q":
            continue
        for count in range(4, 9):
            row = turns[start : start + count]
            if len(row) != count or None in row:
                break
            if row[-1][4:] != ("a", "q"):
                continue
            authors = [v[2] for v in row]
            kinds = [v[4] for v in row]
            managers = {u[2] for u in row if u[4] == "a"}
            if not (
                3 <= len(set(authors)) < count
                and kinds.count("q") >= 2
                and any(authors.count(n) > 1 for n in managers)
            ):
                continue
            if any(a[2] == b[2] or a[4] == b[4] == "q" for a, b in pairwise(row)):
                continue
            size = sum(len(q[3]) for q in row)
            if not 130 <= size <= prior.MAX_WINDOW:
                loss["width"] += 1
                continue
            if sum(len(q[3]) >= 12 for q in row) < 3:
                continue
            ids = {k: "发言人" + chr(65 + j) for j, k in enumerate(dict.fromkeys(authors))}
            clean = [[ids[n], v] for _, _, n, v, *_ in row]
            refs = [row[0][0] + 1, row[-1][1]]
            loss["eligible"] += 1
            yield refs, clean, "".join(kinds), {sha(k.encode()) for k in managers}
