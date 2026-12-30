"""Typed, ordered roles from the cited clauses only.

Keep the speaker, person doing the work, client and addressee separate.
Unrecognized names and ambiguous role assignments produce no hard finding.
"""

import re
from dataclasses import dataclass
from itertools import islice

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    claim_edits as edits,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    proposition,
)
from meeting_agent.studio import (
    support_alignment as align,
)

UNITS = re.compile(r"[^，,。！？!?；;\n]+")
DEPT = re.compile(
    r"(?:^|[，,。；;让请由])([一-龥]{2,5}?(?:小组|团队|中心|部门|部|组|处))(?=[一-龥]{2})"
)
SPEAKER = re.compile(r"[一-龥·a-z0-9]{2,16}")
ACTORS = re.compile(
    roles.SUBJECT.pattern + r"|(?:发言人|参会者)[a-z]|甲方|乙方|丙方|项目经理|采购方|销售方"
)
UNCLEAR = {
    "公司",
    "企业",
    "行业",
    "产业",
    "集团",
    "团队",
    "部门",
    "产品",
    "用户",
    "客户方",
    "我们",
    "我方",
    "发言",
    "主持人",
    "答复方",
    "提问方",
    "未知",
}
VOICE = re.compile(r"^[“「]?(?:但|另外|目前|现在|随后|接下来|同时|此外|还有|然后|这次|仍然|其实)*")
AUX = re.compile(
    r"^(?:已经|会|将|请|要|仍|还|在|并|来|已|正|拟|继续|继续由|主要|需要|负责|安排|承担|跟进|把|由)*"
)
ASSIGN = re.compile(r"(?:委托|委派|安排|请|交由|指派|让)")
TRANSFER = re.compile(r"(?:交付|递交|发给|转给|发送|移交|转交|提交|交给|提供)")
LIMIT = re.compile(
    r"(?:取消|更正|改为|并非|并未|前一|刚才说|不是|原本|原来|改由|改成|之后|已变|有时|也可|另有|不再|共同|分别|一起|和我|代表)"
)
PASSIVE = re.compile(r"^([一-龥a-z0-9·]{2,16})受([一-龥a-z0-9·]{2,16})委托(负责.{3,48})$")


class Skip(ValueError):
    """No confident parse."""


@dataclass(frozen=True)
class Span:
    ref: str
    start: int
    end: int
    body: str
    who: str
    asked: bool

    def mark(self):
        return proposition.Support(self.ref, self.start, self.end).public()


@dataclass(frozen=True)
class Fact:
    actor: str
    object: str
    work: str
    relation: str
    span: Span


def units(local, refs):
    for u in local:
        if u["id"] not in refs:
            continue
        who = roles.norm(u.get("speaker") or "").strip()
        for m in UNITS.finditer(u["text"]):
            body = roles.norm(m[0]).strip()
            end = m.end()
            if len(body) >= 2:
                yield Span(
                    u["id"], m.start(), end, body, who, u["text"][end : end + 1] in ("?", "？")
                )


def known(items, local):
    group = {roles.norm(r.get("speaker") or "").strip() for r in local}
    names = {n for n in group if SPEAKER.fullmatch(n)}
    for u in items:
        names.update(ACTORS.findall(u.body))
        names.update(
            v.rsplit("由", 1)[-1]
            for v in DEPT.findall(u.body)
            if len(v.rsplit("由", 1)[-1]) >= 3
            and not re.search("我们|内部|外部|全部|总部|提出|负责|各个|某个|一个|一组|部分", v)
        )
    return sorted(names - UNCLEAR, key=lambda n: (-len(n), n))


def parse(u, names):
    text = VOICE.sub("", u.body, count=1)
    if not text or len(text) > 130 or u.asked or LIMIT.search(text) or edits.UNCERTAIN.search(text):
        return None
    if text.startswith(("我们", "我")) and not re.match("我(?:的|司|方|们公司|们团队)", text):
        if u.who not in names:
            return None
        text = u.who + text[2 if text.startswith("我们") else 1 :]

    def read(s):
        for name in names:
            if s.startswith(name):
                return name, s[len(name) :]
        raise Skip

    def fact(actor, other, payload, kind):
        terms = paths.words(AUX.sub("", payload, count=1).replace("了", ""))
        if len(terms) < 2 or actor == other:
            return None
        return Fact(actor, other, terms, kind, u)

    try:
        # A work item can precede its agent in a 由 construction.
        start = text
        actual = re.fullmatch(r"(.{0,20}?)由(.{4,80})", text)
        if actual and not actual[1].endswith(("是", "缘", "理", "自", "原", "经")):
            actor, tail = read(actual[2])
            start = actor + tail + re.sub(r"^.{0,8}?有一(?:个|批|份|项|套|笔)", "", actual[1])
        actor, tail = read(start)
        intro = re.sub(r"^(?:已|将|会|要|是|已经)*", "", tail)
        if intro.startswith("受"):
            origin, rest = read(intro[1:])
            if rest.startswith("委托"):
                return fact(origin, actor, rest[2:], "delegate")
        if mode := ASSIGN.match(intro):
            target, rest = read(intro[mode.end() :])
            return fact(actor, target, rest, "delegate")
        # Two surface orders for the same directed edge.
        if TRANSFER.search(tail):
            if intro.startswith(("给", "向")):
                target, rest = read(intro[1:])
                if m := TRANSFER.match(rest):
                    return fact(actor, target, rest[m.end() :], "deliver")
            for m in TRANSFER.finditer(tail):
                later = tail[m.end() :].removeprefix("给")
                if not later:
                    continue
                try:
                    target, rest = read(later)
                except Skip:
                    continue
                return fact(actor, target, tail[: m.start()] + rest, "deliver")
        if any(
            tail.startswith(p)
            for p in ("的", "和", "与", "向", "及", "、", "对", "中", "作为", "从", "给", "由")
        ):
            return None
        if not tail or len(tail) > 80:
            return None
        return fact(actor, "", tail, "work")
    except Skip:
        return None


def matching(a, b):
    if min(len(a), len(b)) < 4:
        return a == b
    n = max(len(a), len(b))
    order = align.subsequence(a, align.index(b)) * len(a) / n
    if order >= 0.81:
        return True
    # Reordering a short object and verb is permitted only if their
    # character multiset also agrees and there are two exact pair anchors.
    return sorted(a) == sorted(b) and len(set(paths.grams(a)) & set(paths.grams(b))) >= 2


PHASES = tuple(
    re.compile(regex)
    for regex in (
        "^制定|^起草|^拟订|^编写|^拟定",
        "^执行|^落实|^实施|^推行",
        "^批准|^审批|^审核|^评审|^审查|^签署",
    )
)


def different_phase(a, b):
    first = next((i for i, verb in enumerate(PHASES) if verb.match(a)), None)
    second = next((i for i, verb in enumerate(PHASES) if verb.match(b)), None)
    return (
        first is not None
        and second is not None
        and first != second
        and a[2:] == b[2:]
        and len(a) > 4
    )


def contrast(local, refs, text, items):
    roster = known(items, local)
    if len(roster) < 2 or len(roster) > 24 or len(text) > 270 or edits.UNCERTAIN.search(text):
        return None
    facts = [f for u in items if (f := parse(u, roster))]
    for part in UNITS.finditer(roles.norm(text)):
        if not (
            target := parse(
                Span(
                    "",
                    0,
                    0,
                    re.split(r"并(?:且|同时)?(?!未|不|非)", part[0], maxsplit=1)[0],
                    "",
                    False,
                ),
                roster,
            )
        ):
            continue
        rivals = []
        for f in facts:
            if not matching(target.work, f.work):
                continue
            if target.relation == f.relation == "work":
                if len(target.work) < 4:
                    continue
                if target.actor == f.actor:
                    break
                if roles.ROLE_TYPES.get(f.actor, f.actor) == roles.ROLE_TYPES.get(
                    target.actor, target.actor
                ):
                    continue
                rivals.append(f)
            elif f.relation == target.relation:
                if (target.actor, target.object) == (f.actor, f.object):
                    break
                if (target.actor, target.object) == (f.object, f.actor) or (
                    f.actor != target.actor and f.object == target.object and len(f.work) >= 4
                ):
                    rivals.append(f)
            elif f.relation == "delegate" and target.relation == "work":
                if target.actor == f.object:
                    break
                if target.actor == f.actor and len(f.work) >= 4:
                    rivals.append(f)
        else:
            if (
                rivals
                and len(
                    {
                        f.object
                        if target.relation == "work" and f.relation == "delegate"
                        else f.actor
                        for f in rivals
                    }
                )
                == 1
            ):
                # A second, partially parsed mention with the required party
                # and action makes the contrast inconclusive.
                anchors = set(paths.grams(target.work))
                excluded = [u.span for u in rivals]
                if target.relation == "work" and all(q.work == target.work for q in rivals):
                    excluded.extend(
                        f.span
                        for f in facts
                        if f.relation == "work"
                        and f.actor == target.actor
                        and different_phase(f.work, target.work)
                    )
                if any(
                    target.actor in v.body
                    and v not in excluded
                    and len(anchors & set(paths.grams(v.body))) >= max(1, len(anchors) * 0.55)
                    for v in items
                ):
                    continue
                return [r.span.mark() for r in rivals[:2]]
    return None


def passive(local, refs, text):
    """Prove one exact full-clause alternation; never downgrade a correction."""
    if len(refs) > 5 or len(text) > 90:
        return None
    match = PASSIVE.fullmatch(proposition.plain(text))
    if not match or match[1] == match[2]:
        return None
    expected = match[2] + "委托" + match[1] + match[3]
    candidates = [t for t in local if t["id"] in refs]
    hits = [
        t
        for t in candidates
        if proposition.plain(t["text"]) == expected and not proposition.is_question(t)
    ]
    if len(hits) != 1 or any(LIMIT.search(t["text"]) for t in candidates):
        return None
    if any(
        v in match[1] + match[2]
        for v in ("与", "和", "原", "将", "未", "并", "应", "正", "已", "不", "由", "非")
    ):
        return None
    for t in candidates:
        if t != hits[0] and (match[1] in t["text"] or match[2] in t["text"] or "负责" in t["text"]):
            return None
    return proposition.Support(hits[0]["id"], 0, len(hits[0]["text"]))


def limited(local, refs):
    if not 1 <= len(refs) <= 5:
        return []
    spans = list(islice(units(local, refs), 97))
    return spans if len(spans) <= 96 else []
