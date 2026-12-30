"""Compare explicit responsibility and purpose rows, including those missed by triage.

This path is deliberately independent of the learned risk score. It needs
*both* a displaced object and a conflicting owner or purpose in the original
citations. An absent word, similar product name, or a question alone cannot
establish a contradiction.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import claim_sequence, proposition
from meeting_agent.studio import participant_evidence as roles

PART = re.compile(r"[^，,。;；！？!?\n]+[，,。;；！？!?]?")
DUTY = r"负责|承担|承接|主导|牵头|办理|管理|执行|面向|供给"
AIM = r"适用于|应用于|用来|用于|目的是|旨在|以便"
ACT = re.compile(f"(?:{DUTY}|{AIM})")
PURPOSE = re.compile(AIM)
AGENT = re.compile(
    r"^(?:其中|另外|其次|此外|同时|而|由)?(.{2,36}?)(?:将|主要|具体|统一|来|共同|各自|分别|共同来|主要是)?$"
)
PASSIVE = re.compile(rf"^(.{{3,64}}?)由(.{{2,22}}?)(?:来|共同|一起|分别)?({DUTY})$")
COORDINATED = re.compile(r"与|和|、|以及|及")
UNSAFE = re.compile(
    "取消|更正|作废|不再|并非|并未|没有|不能|不是|撤回|否认|无需|并不|改为|取代|暂不|有人|无须|仍未|尚未|从未|未经|未曾|不适用|代为|转交|委托|所有|他们|各自|其余|另一|比如|例如|曾经|原定|假设|如果|假如|能否|是否|尚在|考虑|待定|初步|看法|暂时|拟由|原本|他人|[?？:：「」“”]"
)
GENERIC = re.compile(
    r"^(?:企业|团队|公司|集团|部门|产品|工作|任务|机构|大家|有人|双方|我们|他们|相关方|项目|人员|方案|共同|主要|第一|第二|分别|两家|各方|一家|其中|其他|分别是|一个|一个人|负责人|目前|发言人|提问方|接下来)$"
)


@dataclass(frozen=True)
class Binding:
    actors: tuple
    relation: str
    obj: str
    reason: bool
    span: object = None


def split(phrase):
    m = AGENT.fullmatch(phrase)
    if not m:
        return ()
    names = COORDINATED.split(m[1])
    if not 1 <= len(names) <= 4 or len(set(names)) != len(names):
        return ()
    if len(names) > 1 and "分别" in phrase:
        return ()
    if any(
        not re.fullmatch(r"[a-z0-9一-鿿]{2,16}", x) or GENERIC.fullmatch(x) or ACT.search(x)
        for x in names
    ):
        return ()
    return tuple(names)


def parse(sentence, point=None):
    line = roles.norm(sentence).strip(",;。!? ")
    if not 7 <= len(line) <= 112 or UNSAFE.search(sentence) or not (match := ACT.search(line)):
        return None
    if m := PASSIVE.fullmatch(line):
        obj, subject, verb = m[1], m[2], m[3]
    else:
        obj, subject, verb = line[match.end() :], line[: match.start()], match[0]
    heads = split(subject)
    if not heads or not 3 <= len(obj) <= 64 or ACT.search(obj):
        return None
    return Binding(heads, verb, obj, bool(PURPOSE.fullmatch(verb)), point)


def rows(turns):
    for row in turns:
        if proposition.is_question(row):
            continue
        for match in PART.finditer(row["text"]):
            p = proposition.Support(row["id"], match.start(), match.end())
            if item := parse(match[0], p):
                yield item


def anchor(obj, record):
    # Support may be more specific than the draft, but only if the
    # complete draft object is present. Never use reverse containment.
    return obj == record.obj or len(obj) >= 5 and record.obj.startswith(obj)


def contrast(claim, table):
    scope = [r for r in table if r.relation == claim.relation]
    present = [r for r in scope if anchor(claim.obj, r)]
    if not present:
        return None
    for actor in claim.actors:
        if any(actor in r.actors for r in present):
            continue
        own = [r for r in scope if actor in r.actors]
        if not own:
            continue
        # A rephrasing, narrower use, or alternate reference to the same
        # party is not a clean competing assignment.
        if any(
            claim.obj in r.obj
            or r.obj in claim.obj
            or claim_sequence.cover(
                claim_sequence.features(claim.obj), claim_sequence.features(r.obj)
            )
            > 0.38
            for r in own
        ):
            continue
        if any(actor in other or other in actor for r in present for other in r.actors):
            continue
        return own[0], present[0]
    return None


def check(local, refs, text, strict):
    if (
        not 2 <= len(local) <= 25
        or not 1 <= len(refs) <= 5
        or len(set(refs)) != len(refs)
        or len(text) > 480
        or not ACT.search(roles.norm(text))
    ):
        return None
    cited = proposition.cited_rows(local, refs)
    if (
        not cited
        or UNSAFE.search(text)
        or any(not v.get("speaker") or UNSAFE.search(v["text"]) for v in cited)
    ):
        return None
    table = list(rows(cited))
    if not 2 <= len(table) <= 32:
        return None
    for m in PART.finditer(text):
        if not (item := parse(m[0])) or not (proof := contrast(item, table)):
            continue
        link = item.reason
        return ("exchange_join" if link else "exchange_speaker"), dict(
            review_evidence=[p.span.public() for p in proof],
            route=dict(
                mode="strict" if strict else "auto",
                action="withhold",
                check="joint" if link else "participant",
                detail="原话把这个用途写在另一项措施或产品下，请逐项检查。"
                if link
                else "这两处原话分别列出了分工。请核对改述中的工作对象是否被交给了另一方。",
            ),
        )
    return None
