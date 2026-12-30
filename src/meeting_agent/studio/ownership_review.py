"""Choose the evidence needed for one claim; never give missing evidence a pass.

Cutoffs are margins in two frozen decision models. A local contrast has to
identify a quoted position. Ambiguous material keeps the existing outcome or
a notice, and a partially usable response is never reused as a task decision.
"""

import re

from meeting_agent.studio import (
    chain_relief,
    claim_chain,
    claim_resolution,
    claim_sequence,
    edge_proof,
    event_links,
    meaning,
    owner_proof,
    proposition,
    support_policy,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    predicate_review as evidence,
)

PROFILE = {"attributed": 0.0, "deliberate": 0.25, "limited": 0.50}
TERMS = re.compile(
    r"^(?:发言人|发言方|参会者)[a-z](?:提出|说明|强调|认为|表示|指出|提到|分享|建议)"
)
BINDING = re.compile(
    r"上述|这笔|此事|前面|后一|接下来|另一个|如前|那项|后者|前者|其他人|一致|共同|指派|分工|交给|承诺|待定|原定|计划|更正|确定|约定|授权|委托|合同|撤销|宣布|全体|提问|答复|询问|反对"
)
MESSAGES = {
    "owner": (
        "exchange_speaker",
        "同一家机构后面的几项做法，依据分散在不同发言人名下。请核对实际执行方。",
    ),
    "measurement": (
        "exchange_speaker",
        "数值可以找到，但紧邻的机构名称不同。请对照两处原话，确认指标属于谁。",
    ),
    "association": (
        "exchange_join",
        "两段描述分别有依据。要求它们出现在同一段说明中时，缺少连接这两个事实的支持。请核对所写的影响或目的。",
    ),
    "splice": (
        "exchange_join",
        "两句都能找到原话，但合并后多了一层解释。请确认说话人是否把前一件事当作后一件事的原因或手段。",
    ),
}


def cut(mode, kind, text, refs, values):
    base = 1.25
    # A few words from an adjacent turn may match the topic just as
    # well. Distinguish a single local overlap from a pervasive mismatch.
    if (
        kind == "outside"
        and len(refs) == 1
        and TERMS.match(roles.norm(text))
        and values.get("x_mean_outside", 0) <= 0.1
        and not values.get("x_lost_speaker")
    ):
        return 2.5
    if (
        kind == "voice"
        and values.get("x_lost_speaker", 0) > 0.35
        and values.get("p_speaker", 0) > 0.12
    ) or (kind == "summary" and values.get("x_lost_speaker")):
        base = 0.85
    elif kind == "premise" and len(refs) > 1:
        base = 1.0
    return base + PROFILE[mode]


def additional(local, refs, text, strict):
    if not evidence.bounded(local, refs, text) or len(text) > 640:
        return None
    if any(
        meaning.compact(text) in meaning.compact(row["text"]) for row in local if row["id"] in refs
    ):
        return None
    for label, fn in (
        ("measurement", owner_proof.numbers),
        ("splice", edge_proof.minimal_pair),
        ("owner", owner_proof.substitution),
        ("association", edge_proof.association),
    ):
        if points := fn(local, refs, text):
            code, detail = MESSAGES[label]
            return code, dict(
                route=dict(
                    mode="strict" if strict else "auto",
                    action="withhold",
                    check="joint" if code == "exchange_join" else "participant",
                    detail=detail,
                ),
                review_evidence=points,
            )
    return None


def restore(local, refs, text, existing):
    code, fields = existing
    if (
        code != "exchange_join"
        or fields["route"]["mode"] != "auto"
        or fields["route"]["action"] != "withhold"
        or not fields.get("review_evidence")
        or not owner_proof.voices(local, refs, text)
    ):
        return None
    return code, {
        **fields,
        "route": {
            **fields["route"],
            "action": "remind",
            "detail": "已按署名分别找到对应的发言。请确认改述没有把不同人的观点写成共同结论，或新增因果联系。",
        },
    }


def independent(items, catalog, position):
    """A second route for one disjoint, signed item after numeric refusal.

    The caller has already checked every raw item's values and references.
    A successful item is still subject to all normal verification, with the
    entire meeting as context. Do not infer a numeric result by proximity.
    """
    from meeting_agent.studio import exchange_check
    from meeting_agent.studio.chain_review import score

    if not 2 <= len(items) <= 8:
        return False
    row = items[position]
    refs = row["refs"]
    if len(refs) != 1 or any(
        set(refs) & set(u["refs"]) for k, u in enumerate(items) if k != position
    ):
        return False
    text = row["text"]
    line = roles.norm(text)
    if not 12 <= len(text) <= 200 or BINDING.search(text) or proposition.CONTINUES.search(line):
        return False
    if any(
        p.search(text)
        for p in (
            claim_resolution.BARRIER,
            claim_resolution.PROTECTED,
            chain_relief.SENSITIVE,
            meaning._CAUSE_ADDED,
            event_links.EXTRA,
            owner_proof.MOVED,
        )
    ):
        return False
    source = catalog[refs[0]]
    if not source.get("speaker") or proposition.is_question(source):
        return False
    turns = list(catalog.values())
    local = exchange_check.nearby(turns, {u["id"]: i for i, u in enumerate(turns)}, refs)
    if not evidence.bounded(local, refs, text):
        return False
    rows, statement = support_policy.normalized(local, text)
    signature = next(u.get("speaker") or "" for u in rows if u["id"] == refs[0])
    normalized = roles.norm(statement)
    if (
        not TERMS.match(normalized)
        or not normalized.startswith(roles.norm(signature))
        or set(claim_sequence.NAMED.findall(normalized)) != {roles.norm(signature)}
    ):
        return False
    if any(t not in source["text"] for t in claim_sequence.COUNT.findall(text)):
        return False
    claim = evidence.extract(local, refs, text)
    if not claim:
        return False
    f = claim.values
    if (
        f.get("x_local_average", 0) < 0.55
        or f.get("x_support_floor", 0) < 0.4
        or any(
            f.get(k)
            for k in (
                "two_sources",
                "x_lost_speaker",
                "x_unknown_label",
                "x_unquoted_identity",
                "x_outside",
                "x_asking",
            )
        )
    ):
        return False
    graph = claim_chain.measure(local, refs, text)
    if not graph or score(graph[0], path=True) >= 0:
        return False
    matrix = claim_sequence.compare(local, refs, text)
    return bool(matrix and score(f | claim_resolution.pool(matrix), path=False) < 0)
