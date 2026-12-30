"""Match directed roles, event frequency and linked actions to unedited citations."""

import re

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    chain_relief,
    event_links,
    event_roles,
    meaning,
)

OPEN = re.compile("暂未|尚未|没有|还没|未能|未作|未做|并未")
DECISION = re.compile(r"(?:已经?|正式|最终)(?:作出|做出)?(?:决定|确定|确认)([^，。；!?！？]{3,32})")
PENDING = re.compile(r"(?:暂未|尚未|没有|还没|未能|未作|未做|并未)(?:作出|做出)?(?:决定|确定|确认)")
ACCEPTANCE = re.compile(
    r"(?:获批|审批通过|(?:已(?:经)?通过了?|通过了).{0,16}(?:审批|验收|评审|审核))"
)
ADVANCE = re.compile(r"(?:计划|预计|预定|准备|打算|拟).{0,14}(?:评审|审批|验收|审核|评估)")
TIMEOUT = re.compile("后来|随后|更正|改为|最终|刚刚|今天已经|现已")


def response(items, text):
    """Do not turn an explicit nondecision into a commitment by reusing a question."""
    if len(items) > 16 or len(text) > 120 or OPEN.search(text) or "?" in text or "？" in text:
        return None
    if any(
        TIMEOUT.search(v.body) or DECISION.search(v.body) or ACCEPTANCE.search(v.body)
        for v in items
    ):
        return None
    if m := DECISION.search(text):
        action = paths.words(m[1]).replace("了", "")
        if len(action) >= 3:
            pending = [v for v in items if PENDING.search(v.body)]
            asked = [v for v in items if v.asked and action in v.body]
            if len(pending) == len(asked) == 1 and asked[0].ref != pending[0].ref:
                # Bind the negative reply to the named action or its object,
                # not to an unrelated question elsewhere in the meeting.
                related = [v for v in items if v.ref == pending[0].ref]
                if any(action[-2:] in v.body for v in related):
                    return "commitment", [asked[0].mark(), pending[0].mark()]
    if ACCEPTANCE.search(text):
        for v in items:
            if (
                ADVANCE.search(v.body)
                and len(meaning._features(v.body) & meaning._features(text)) >= 2
            ):
                return "state", [v.mark()]
    return None


def frequency(items, text):
    fixed = {k for k, q in chain_relief.periods(text) if not q}
    for unit in sorted(fixed):
        evidence = [
            (s, q) for s in items for name, q in chain_relief.periods(s.body) if unit == name
        ]
        if not evidence or any(not q for _, q in evidence):
            continue
        pairs = set(paths.grams(text))
        for row, _ in evidence:
            # The same time unit alone cannot identify a business event.
            body = chain_relief.FREQUENCY.sub("", row.body)
            if not row.asked and len(pairs & set(paths.grams(body))) >= 3:
                return "qualifier_period", [row.mark()]
    return None


NOTES = {
    "qualifier_period": "原话只描述大致频率。请核对改写是否变成每次都发生。",
    "state": "原话仍在安排评估。请核对事项是否已经通过审批或验收。",
    "commitment": "有人提出了这个问题，但答复尚未作出决定。请核对两处发言。",
    "exchange_speaker": "请对照原话，确认谁委托、谁执行、谁接收。相同动作可能被写在另一方名下。",
    "exchange_join": "两项事实各有出处，请核对它们之间的目的或因果联系。",
}


def contrast(local, refs, text):
    items = event_roles.limited(local, refs)
    if not items or len(text) > 320 or event_links.EXTRA.search(text):
        return None
    if any(meaning.compact(text) in meaning.compact(v["text"]) for v in local if v["id"] in refs):
        return None
    if found := frequency(items, text) or response(items, text):
        return found
    if points := event_roles.contrast(local, refs, text, items):
        return "exchange_speaker", points
    if points := event_links.contrast(text, items):
        return "exchange_join", points
    return None


def mark(finding, strict):
    code, points = finding
    return code, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="participant" if code == "exchange_speaker" else "joint",
            detail=NOTES[code],
        ),
        review_evidence=points,
    )
