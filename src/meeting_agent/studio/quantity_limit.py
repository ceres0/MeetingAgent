"""Detect when a quoted bound has become an exact quantity.

Match a value together with its unit in the original text. Only an explicit
bound on every matching occurrence is decisive. Ranges, transformations and
arithmetic remain the responsibility of the numeric validator.
"""

import re

from meeting_agent.studio import proposition

AMOUNT = re.compile(
    r"(?<![.．\d])(?<!\d,)(?<!\d，)(?P<value>(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?)\s*(?P<more>余|多)?\s*"
    r"(?P<unit>(?:万|亿|千|百)?(?:个月|个|家|套|项|件|人|台|辆|名|例|所|座|次|类|间|位|款|吨|笔|只|轮|条|户|亩|张|元|股|公里|平方米|千瓦|天|周|小时|分钟|部|箱|份)|[%％]|个百分点)"
)
BEFORE = re.compile(
    r"(?:不低于|不高于|不少于|不多于|不超过|未达(?:到)?|至少|至多|高于|低于|大于|小于|不到|不足|接近|超(?:过)?|超过了|逾|约|(?<!最)近|多于|少于|将近|大概|大约|约为|超过约|[<>≤≥])\s*$"
)
AFTER = re.compile(r"\s*(?:上下|以上|以下|以内|左右|有余|以外|之内)")


def mentions(text):
    for m in AMOUNT.finditer(text):
        before = BEFORE.search(text[: m.start()])
        after = AFTER.match(text, m.end())
        number = (
            m["value"]
            .replace("．", ".")
            .replace(",", "")
            .replace("，", "")
            .translate(str.maketrans("０１２３４５６７８９", "0123456789"))
        )
        key = (number, m["unit"].replace("％", "%"))
        start = before.start() if before else m.start()
        end = after.end() if after else m.end()
        yield key, bool(before or after or m["more"]), start, end


def changed(rows, statement):
    if not any(c.isdigit() for c in statement):
        return None
    targets = {k for k, limited, _, _ in mentions(statement) if not limited}
    if not targets:
        return None
    known = set()
    bounded = {}
    for row in rows:
        if len(row["text"]) > 1000:
            return None
        for key, limited, i, j in mentions(row["text"]):
            if key not in targets:
                continue
            if limited:
                bounded.setdefault(key, proposition.Support(row["id"], i, j))
            else:
                known.add(key)
    return next((p for key, p in bounded.items() if key not in known), None)


def assess(local, refs, statement, strict):
    if mark := changed([row for row in local if row["id"] in refs], statement):
        return "exchange_credit", dict(
            route=dict(
                mode="strict" if strict else "auto",
                action="withhold",
                check="joint",
                detail="请核对数字前后的限定。原话只说明约数、上限或下限，改述把它写成了确定数量。",
            ),
            review_evidence=[mark.public()],
        )
    return None
