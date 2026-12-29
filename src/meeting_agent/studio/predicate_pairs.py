"""Detect narrow slot substitutions on a common, traceable event.

Keep source spans in their original coordinates. If another quoted turn
supports the complete relation, the contrast is inconclusive.
"""

import re
from itertools import islice

from meeting_agent.studio import assertion_join as joins
from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition
from meeting_agent.studio import support_conflicts as base

EVENT = r"(验收|核准|审批|签约|登记|审核|交接|交付|发货|付款|备案|复核|上线|投产|完工|发布|认证)"
WAIT = re.compile(
    r"(?:尚待|仍待|有待|还待|仍需|还需|尚需|还未|尚未|正等待|等待|未能|未通过|没有通过)(?:完成|通过|进行)?([一-鿿a-z0-9]{0,12}?)"
    + EVENT
)
FINAL = re.compile(
    r"(?:已经|现已|业已|已|成功)(?:完成了?|通过了?|进行了?|取得了?)?([一-鿿a-z0-9]{0,12}?)" + EVENT
)
TARGET = re.compile(
    r"(?:向|为|给)([一-鿿a-z0-9]{2,20}?)(提供|交付|开通|提交|分发)([一-鿿a-z0-9]{3,24})"
)
GOAL = re.compile(r"旨在|意在|意图|目的是|用以|以便|为的是")
PARALLEL = re.compile("^(?:同时|此外|另有|另一方面|另外|另一个|与此同时)")
OPEN = re.compile(
    r"不确定|可能|也许|或许|假如|暂不|是否|无需|没有|并非|不代表|不能|还没|尚未|取消|条件|如果|确实吗|[?？]"
)
SHIFT = re.compile(
    r"另一个|另一项|其他|之前|曾经|当时|上次|后来|现在已经|如今|最终|改为|一度|早期|随后|更正|原来|撤回"
)
CONTEXT = re.compile(
    "客户|用户|大家|各位|相关|部分|有关|企业|该|他们|自己的|对方|本地|提供|分别|各自"
)


def stage(text, items):
    for done in FINAL.finditer(text):
        term = done[1] + done[2]
        # Two different subjects might legitimately have different outcomes.
        evidence = [r for r in items if done[2] in r.line]
        if len(evidence) != 1:
            continue
        row = evidence[0]
        if SHIFT.search(row.source["text"]):
            continue
        if any(v[1] + v[2] == term for v in WAIT.finditer(row.line)):
            prefix = text[: done.start()].rsplit(",", 1)[-1]
            if prefix and len(prefix) >= 2 and prefix not in roles.norm(row.source["text"]):
                continue
            return [row.mark()]
    return []


def target(text, items):
    for statement in base.SEGMENT.findall(text):
        if not (m := TARGET.search(statement)):
            continue
        recipient, verb, what = m.groups()
        if CONTEXT.search(recipient) or len(recipient) < 4:
            continue
        rivals = [r for r in items if what in r.line]
        if len(rivals) != 1:
            continue
        row = rivals[0]
        p = TARGET.search(row.line)
        if (
            p
            and len(p[1]) >= 4
            and not CONTEXT.search(p[1])
            and p.groups()[1:] == (verb, what)
            and not (set(paths.grams(p[1])) & set(paths.grams(recipient)))
            and not (m[1] in p[1] or p[1] in m[1])
        ):
            recipients = [r for r in items if recipient in r.line]
            if not recipients:
                return [row.mark()]
            # The source contains two real pairs. A claim may have
            # transferred the second object to the first recipient.
            if len(recipients) == 1 and (q := TARGET.search(recipients[0].line)):
                if (
                    q[1] == recipient
                    and q[2] == verb
                    and not set(paths.grams(what)).intersection(paths.grams(q[3]))
                ):
                    return [recipients[0].mark(), row.mark()]
    return []


def purpose(text, items):
    def locate(part):
        pairs = set(paths.grams(part))
        if len(pairs) < 4:
            return None
        scores = [(len(pairs.intersection(paths.grams(v.line))), j) for j, v in enumerate(items)]
        (n, i), (other, _) = sorted(scores, reverse=True)[:2]
        if n < 3 or n / len(pairs) < 0.54 or other >= n * 0.64:
            return None
        return i

    if len(items) < 2:
        return []
    for m in islice(GOAL.finditer(text), 6):
        left = joins.RESET.split(text[: m.start()].strip(", "))[-1]
        right = joins.RESET.split(text[m.end() :])[0].split(",", 1)[0]
        a, b = locate(left.split(",")[-1]), locate(right)
        if a is None or b is None or a >= b:
            continue
        lead, follow = items[a], items[b]
        if lead.source["id"] != follow.source["id"] or not PARALLEL.match(follow.line):
            continue
        if any(
            joins.EDGE.search(z.line) or joins.ANAPHORA.search(z.line) for z in items[a : b + 1]
        ):
            continue
        if any(GOAL.search(z.line) for z in items):
            continue
        return [lead.mark(), follow.mark()]
    return []


def contrast(local, refs, claim):
    text = roles.norm(claim)
    if (
        len(text) > 400
        or OPEN.search(text)
        or not (FINAL.search(text) or GOAL.search(text) or TARGET.search(text))
    ):
        return None
    quoted = [r for r in local if r["id"] in refs and not proposition.is_question(r)]
    if not quoted or any(text.rstrip("。") in roles.norm(v["text"]) for v in quoted):
        return None
    items = list(islice(base.slices(quoted), 80))
    if not 1 <= len(items) < 80:
        return None
    for fn, key in ((stage, "stage"), (target, "target"), (purpose, "purpose")):
        if points := fn(text, items):
            return key, points
    return None
