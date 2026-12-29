"""Verify single edits that bind two otherwise well-supported arguments.

The surrounding facts are matched independently. Only a unique, strongly
anchored reading with no competing witness can turn a contrast into a veto.
"""

import re
from itertools import islice

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import clause_trace as cue
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition
from meeting_agent.studio import support_alignment as align
from meeting_agent.studio import support_conflicts as segments

UNCERTAIN = re.compile(
    "可能|假设|猜测|推测|是否|尚未|尚无|未必|并非|需核|没有证据|不一定|尚不能|不确定|未明确|无法确认|提问|询问|比如|例如|并未"
)
CONDITION = re.compile("如果|假如|一旦|只要|若(?!干)|除非|在.{1,22}前提下|只有")
RESULT = re.compile(r"(?:就|才|方)(?:可以|能够|允许|会|有权|能|可)")
QUALIFIED = re.compile(
    "若(?!干)|视情况|满足|通过后|获批|经由|前提|有条件|再决定|(?:在|待).{1,20}(?:后|时)|才能|才会|才可以|取决于|待定|之后"
)
SPLICE = re.compile(
    r"推动|带动|引发|促成|促使|促进|带来|引起|使得|造成|导致|进而|从而|以便|旨在|意在|为了"
)
POSSIBLE_LINK = re.compile(
    r"因为|原因|影响|因素|导致|推动|带动|促|造[成就]|有助|为了|利用|以便|旨在|通过|由此|得益|为此|为了|从而|所以|借助|继而|使|因而|因此|帮助|结果|考虑到|驱动"
)
SELF = re.compile("我自己|本人|我们|我要|我是|我有|我负责|我的|我完成|我觉得|我应该|我起码")
ASCRIPTION = re.compile("认为|评价|表示|指出|介绍|提到|视为|称|说|强调|提出|明确")
ASSERT = re.compile(
    "负责|是|为|已经|完成|作为|担任|属于|承担|主张|同意|决定|无法|缺乏|提出|提交|执行|计划"
)
CONTEXT = re.compile("您|你|对方|他|她|贵方|双方|先生|女士|老师|一致|代表|共同|你们|自称")


def supplement(text, quoted):
    if not CONDITION.search(quoted) or CONDITION.search(text) or QUALIFIED.search(text):
        return ""
    for m in RESULT.finditer(quoted):
        if not CONDITION.search(quoted[: m.start()]):
            continue
        tail = re.split(r"[,。;!?]", quoted[m.end() :], maxsplit=1)[0]
        if (
            len(tail) >= 4
            and m[0][1:] + tail in text
            and not re.search("(?:不|未|没)" + re.escape(m[0][1:] + tail), text)
        ):
            return tail
    return ""


def conditional(text, rows):
    hits = []
    for row in rows:
        for part in proposition.SEGMENT.finditer(row["text"]):
            if tail := supplement(text, roles.norm(part[0])):
                hits.append((tail, row, part))
    if len(hits) != 1:
        return []
    task, r, m = hits[0]
    if sum(roles.norm(t["text"]).count(task) for t in rows) != 1:
        return []
    return [proposition.Support(r["id"], m.start(), m.end()).public()]


def author(text, local, items):
    # The claim explicitly names both the reporter and a different subject.
    # Neither the wording nor matching is special to A/B speaker aliases.
    roster = {roles.norm(t.get("speaker") or "") for t in local}
    roster = {n for n in roster if 2 <= len(n) <= 16}
    authors = {roles.norm(q.source.get("speaker") or "") for q in items}
    if len(authors) != 1 or not authors <= roster:
        return []
    owner = next(iter(authors))
    if not text.startswith(owner):
        return []
    lead = ASCRIPTION.match(text, len(owner))
    if not lead:
        return []
    rest = text[lead.end() :].lstrip(",: ")
    peers = [v for v in roster - {owner} if rest.startswith(v)]
    if len(peers) != 1:
        return []
    peer = peers[0]
    if any(peer in q.line or CONTEXT.search(q.line) for q in items):
        return []
    predicate = ASSERT.match(rest, len(peer))
    if not predicate:
        return []
    body = re.split("[,。;!?]", rest[predicate.end() :], maxsplit=1)[0].replace("的", "")
    if len(body) < 3:
        return []
    found = [q for q in items if body in q.line.replace("的", "") and SELF.search(q.line)]
    return [found[0].mark()] if len(found) == 1 else []


def bridge(text, items):
    if not SPLICE.search(text) or any(POSSIBLE_LINK.search(t.line) for t in items):
        return []

    def find(fragment):
        text = paths.ABSTRACT.sub("", fragment)
        if m := align.PREFIX.match(text):
            text = text[m.end() :]
        pairs = frozenset(paths.grams(text))
        if len(pairs) < 3:
            return None
        found = [(len(pairs.intersection(paths.grams(v.line))), j) for j, v in enumerate(items)]
        (best, i), (n, _) = sorted(found, reverse=True)[:2]
        if best < 3 or best < 0.62 * len(pairs) or n >= best * 0.6:
            return None
        return i

    for m in islice(SPLICE.finditer(text), 5):
        left = re.split("[,。;!?]", text[: m.start()].strip(", "))[-1]
        right = re.split("[,。;!?]", text[m.end() :].lstrip("了, "), maxsplit=1)[0]
        a, b = find(left), find(right)
        if a is None or b is None or a == b:
            continue
        if any(cue.CONCEPT.search(v.line) or cue.MEDIUM.search(v.line) for v in items):
            continue
        return (text[m.end() :].startswith("了"), [items[a].mark(), items[b].mark()])
    return []


def contrast(local, refs, statement):
    text = roles.norm(statement)
    if len(text) > 400 or UNCERTAIN.search(text) or re.search(r"[?？]|「|」", text):
        return None
    quoted = [t for t in local if t["id"] in refs and not proposition.is_question(t)]
    if not quoted or any(text.rstrip("。") in roles.norm(t["text"]) for t in quoted):
        return None
    if points := conditional(text, quoted):
        return "condition", points
    items = list(islice(segments.slices(quoted), 81))
    if not items or len(items) > 80:
        return None
    if points := author(text, local, items):
        return "owner", points
    if len(items) > 1 and (pair := bridge(text, items)):
        result, points = pair
        return ("causal" if result else "possible"), points
    return None
