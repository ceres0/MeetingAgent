"""Look for independent quotations glued by a newly asserted explanation."""

import re

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition
from meeting_agent.studio.turn_alignment import Alignment

# Directional connectives, considered only if two disjoint spans survive
# their removal. A direct reference back to the first statement is a veto.
EDGE = re.compile(
    "旨在|意在|意图(?:是|在于)?|为了|用以|以期|为的是|目的是|以便|借此|使得|从而|"
    "因此|所以|因而|由此|这就|以此|促成|进而|导致|带来|有助于|助力|促使|推动|促进|实现|"
    "归因于|得益于|因为|由于|源于|受益于|依据|以(?=解决|增加|避免|提升|减少|降低|保障|提高|达成|确保|增强|满意)"
)
ANAPHORA = re.compile(
    "上述|前述|该举|此举|为此|对此|前面|上一个|如此|相应|这件事|该项|其中|这两|刚刚|这个原因|延续|刚才|也就是|据此|之所以|这样|相互"
)
OPEN = re.compile(
    "没有|无从|缺少|未能|未必|不能|尚无|尚未|是否|假设|并非|不代表|不能说明|可能吗|怎么|\\?|不确定|如果"
)
RESET = re.compile("[;。!?\\n]")


def split(line):
    for part in RESET.split(line)[:16]:
        if OPEN.search(part):
            continue
        for event in list(EDGE.finditer(part))[:8]:
            before = part[: event.start()].strip(", ")
            after = part[event.end() :].strip(", ")
            # Separate chained operators without depending on their spelling.
            after = EDGE.sub("", after, count=1) if EDGE.match(after) else after
            if min(len(before), len(after)) >= 6:
                yield before[-88:], after[:88], event[0]


def independent(local, refs, text):
    if len(refs) < 2 or len(text) > 800:
        return []
    line = roles.norm(text)
    if "?" in line or not EDGE.search(line):
        return []
    eligible = [t for t in local if t["id"] in refs and not proposition.is_question(t)]
    if len(eligible) < 2:
        return []
    index = Alignment([dict(t, text=t["text"].translate(roles.CHARACTERS)) for t in eligible], refs)
    notes = [roles.norm(t["text"]) for t in eligible]
    for count, (x, y, op) in enumerate(split(line)):
        if count >= 8:
            break
        left = index.rank(x)
        right = index.rank(y)
        a, b = left.top(index.cited), right.top(index.cited)
        if not a or not b or a.turn == b.turn:
            continue
        if min(a.longest, b.longest) < 6 or min(a.ratio(left.total), b.ratio(right.total)) < 0.8:
            continue
        if any(m.turn != a.turn and m.ratio(left.total) > 0.32 for m in left.values) or any(
            m.turn != b.turn and m.ratio(right.total) > 0.32 for m in right.values
        ):
            continue
        if any(ANAPHORA.search(v) or op in v for v in notes):
            continue
        if EDGE.search(notes[a.turn]) and EDGE.search(notes[b.turn]):
            continue
        return [index.mark(a, "cause"), index.mark(b, "effect")]
    return []
