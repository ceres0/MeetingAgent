"""Guard scope changes when a number survives the paraphrase verbatim.

This does not certify a value. Existing unit, date, direction and amount checks
run before this code. Offsets always refer to the unmodified cited utterance.
"""

import re

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import proposition
from meeting_agent.studio import route_checks as markers

NUMBER = re.compile(
    r"(?<![.\d零一二三四五六七八九十百两])(?P<count>"
    + markers.VALUE
    + r")(?:个交易日|个工作日|交易日|工作日|款|户|名|辆|项|笔|个季度|"
    + markers.UNIT
    + r")"
)
PIECE = re.compile(r"[^。!！?？;；，,\n]+")
BEFORE = re.compile("超过|至少|不超过|不高于|不少于|多于|不足|至多|不低于|最高|最低")
AFTER = re.compile(r"^(?:以上|以下|上下|左右|以内|有余|之内|多|余)")
FORECAST = re.compile("预计|预估|估计|预测|有望|力争|可能|目标|预期|希望|拟(?:于|在|将)|计划")
FACT = re.compile(r"已经|实际|截至|已[一-龥]|完成|共计|达成|实现|合计|连续")
TIME = re.compile("中长期|短期|长期|中期|近期|远期")


def quantities(text):
    for part in PIECE.finditer(text):
        clause = part[0]
        previous = 0
        for m in NUMBER.finditer(clause):
            a, b = m.span()
            left = clause[previous:a]
            previous = b
            if m["count"] in "零一二三四五六七八九两" and len(m["count"]) == 1:
                continue
            right = clause[b : b + 5]
            yield m[0], part.start() + a, clause, left, right


def dispute(local, refs, statement):
    targets = list(quantities(statement))
    if not targets or len(targets) > 20 or re.search("询问|提问|是否|何时|[？?]", statement):
        return None
    sources = {}
    for row in local:
        if row["id"] not in refs or proposition.is_question(row):
            continue
        for value, at, _phrase, lead, tail in quantities(row["text"]):
            mark = dict(ref=row["id"], start=at, end=at + len(value), cited=True, kind="anchor")
            soft = bool(FORECAST.search(lead[-20:]))
            bound = bool(BEFORE.search(lead[-6:]) or re.match("^(?:以上|以下|以内)", tail))
            sources.setdefault(value, []).append((soft, bound, mark))
    for value, _, part, left, right in targets:
        found = sources.get(value)
        if not found or not (left or right):
            continue
        if (
            markers.SOFT.search(part)
            or markers.FUTURE.search(part)
            or markers.EQUIVALENT.search(left[-8:])
            or BEFORE.search(left[-8:])
            or re.search(
                "[≈<>≤≥～~—–]|约|至|大于|小于|多达|达不到|超|至少|接近|近$|介于", left[-8:]
            )
            or AFTER.match(right)
        ):
            continue
        soft = all(v[0] for v in found)
        limited = all(v[1] for v in found)
        if soft and FACT.search(left):
            # A hedge preceding a different clause may still govern a list.
            # A separately asserted reason needs its own qualification.
            if not FORECAST.search(statement) or re.search(r"^(?:因|由于|因为)", left):
                return "forecast", found[0][2]
        if limited and not re.search(r"[～~—–-]|至", part):
            return "limit", found[0][2]
    return None


def moved_period(local, refs, statement):
    """A period near one forecast cannot justify restoring a different one.
    Only a veto on recovery, not grounds for withdrawing a statement.
    """
    if not TIME.search(statement):
        return False
    for fragment in PIECE.findall(statement):
        period = TIME.search(fragment)
        if not period:
            continue
        terms = set(paths.grams(fragment[period.end() :]))
        if len(terms) < 2:
            continue
        scores = {}
        for r in local:
            if r["id"] not in refs or proposition.is_question(r):
                continue
            pieces = PIECE.findall(r["text"])
            for j, s in enumerate(pieces):
                scope = TIME.search(s)
                if not scope:
                    continue
                text = s[scope.end() :]
                if len(text) <= 3 and j + 1 < len(pieces):
                    text += pieces[j + 1]
                scores[scope[0]] = max(scores.get(scope[0], 0), len(set(paths.grams(text)) & terms))
        if (
            scores
            and max(scores.values()) >= 2
            and scores.get(period[0], 0) * 2 < max(scores.values())
        ):
            return True
    return False
