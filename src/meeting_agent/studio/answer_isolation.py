"""Isolate independent, original answer items after an unsupported quantity.

The numeric validator still checks every item, including anything ultimately
discarded. A reference failure invalidates the entire payload. No retry,
new text, additional inference or automatic change of source is allowed.
"""

import re

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.proposition import cited_rows, independent_item
from meeting_agent.studio.source_receipt import VALUE_ERRORS

MESSAGES = {
    "unverified_number": "原话不足以核对这条回答中的数字。",
    "unverified_date": "原话不足以核对这条回答中的日期。",
    "unverified_quantity": "数量与单位未能在同一出处核实。",
    "unverified_relation": "数字和所指的对象、口径或时间无法对应。",
    "related_statement": "同一回答中有数值未通过核验，这条陈述也无法单独从原话确认。",
}
BIND = re.compile(
    "前者|后者|前一条|下一条|上一条|以下几项|如前|前述|以上所述|关于上述|两者合计|合计如下|分别如下|下述|仅指上|上述数据|以上数据|均为估计|仅为示意|并非如此|相反|应更正为|不代表实际"
)


def isolate(items, catalog, *, verifier=False):
    """Retain only a verbatim proof or a disjoint, attributed item with two supporting views."""
    from meeting_agent.studio import clause_policy, ownership_review

    expanded = clause_policy.ownership() and not verifier
    if len(items) < 2:
        return None
    refs = {r for item in items for r in item["refs"]}
    if len({catalog[r].get("part") for r in refs}) != 1:
        return None
    # Even a rejected item must have been eligible to refer to the supplied
    # source set. The first numeric exception may mask a later citation error.
    rejected = {}
    for i, item in enumerate(items):
        try:
            check_values([item], catalog)
        except AgentError as exc:
            if exc.code not in VALUE_ERRORS:
                raise
            rejected[i] = exc.code
    if not rejected or any(BIND.search(t["text"]) for t in items):
        return None
    keep = []
    removed = []
    for i, row in enumerate(items):
        code = rejected.get(i)
        if not code:
            sources = [catalog[k] for k in row["refs"]]
            if expanded and clause_policy.guided():
                from meeting_agent.studio import quantity_limit

                if quantity_limit.changed(sources, row["text"]):
                    removed.append(
                        dict(
                            section="items",
                            refs=row["refs"][:],
                            issue="unverified_relation",
                            reason=MESSAGES["unverified_relation"],
                            original_position=i + 1,
                        )
                    )
                    continue
            evidence = cited_rows(sources, row["refs"])
            # A role-only reference to a question may accompany the answer.
            # If an optional model is enabled, match only one unmodified turn.
            if independent_item(row["text"], evidence) and (
                not verifier or (len(row["refs"]) == 1 and row["text"] == evidence[0]["text"])
            ):
                keep.append(row)
                continue
            if expanded and ownership_review.independent(items, catalog, i):
                keep.append(row)
                continue
            if expanded and clause_policy.probed():
                from meeting_agent.studio import separate_evidence

                if separate_evidence.independent(items, catalog, i):
                    keep.append(row)
                    continue
            if expanded and clause_policy.guided():
                from meeting_agent.studio import isolated_proof

                if isolated_proof.proves(items, catalog, i, rejected):
                    keep.append(row)
                    continue
            code = "related_statement"
        removed.append(
            {
                "section": "items",
                "refs": row["refs"][:],
                "issue": code,
                "reason": MESSAGES[code],
                "original_position": i + 1,
            }
        )
    return (keep, removed) if keep else None
