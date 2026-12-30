"""A failed measurement cannot serve as evidence for any retained paraphrase."""

import re

from meeting_agent.studio import (
    claim_chain,
    claim_resolution,
    claim_sequence,
    exchange_check,
    predicate_review,
    proposition,
    support_policy,
)
from meeting_agent.studio import participant_evidence as roles

SIGN = re.compile(
    r"^(?:发言人|参会者)[a-z](?:指出|确认|认为|说明|强调|提到|谈到|介绍|表示|提出|称|分享)"
)
CARRY = re.compile(
    r"^(?:从而|由此|所以|因此|并[且未不]?|同时|也|还|其|这|那么|前述|据此|相对|以上|其中|后者|前者|对于此|上述|该|此|原定|接着|另|他们?|她们?|换句话说)"
)
DEPENDENCE = re.compile(
    r"上述|前文|后文|前述|如前|刚才|先前|其余|共同|两者|据此|以此|由此|基于此|从而|这导致|因而|因此|相反|更正|修改为|撤销|纠正|取消|前一|后一|条件是|取决于|合计|同比|环比|各方|分别由|被要求|指示|授权|委托|负责人|承诺|决定|同意|签订|交由|必须|安排|已确认|合同|否认|反对|答应|[?？]|询问"
)
RELATIVE = re.compile(
    r"数字|数值|数量|时间表|金额|上述|相应|这些|以上|预算|费用为|占比|时间点|目标为|总数|合计|数据为|预计为|达标|达到|前者|后者|其余|前一项|这个数|该数|这笔|这个指标|需求量"
)


def signed_rows(local, refs, text):
    """Resolve an unambiguous initial name even alongside a moderator.

    Only the scoring copy gets a label. Never rewrite the displayed claim,
    a cited body, or any offsets. Reject collisions and indirect mentions.
    """
    rows, raw = support_policy.normalized(local, text)
    if raw != text:
        return rows, raw
    name = next(v["speaker"] for v in local if v["id"] == refs[0])
    if not name or name in support_policy.ROLE or not re.fullmatch(r"[\u3400-\u9fff·]{2,5}", name):
        return rows, raw
    suffix = text[len(name) :]
    if (
        not text.startswith(name)
        or not supports_prefix(suffix)
        or name in suffix
        or support_policy.ALIAS.search(text)
        or any(
            (
                name in v["text"]
                or support_policy.ALIAS.search(v["text"])
                or support_policy.ALIAS.search(v.get("speaker") or "")
                or (v.get("speaker") != name and name in (v.get("speaker") or ""))
            )
            for v in local
        )
    ):
        return rows, raw
    return [
        t | {"speaker": "发言人A"} if t.get("speaker") == name else t for t in local
    ], "发言人A" + suffix


def supports_prefix(suffix):
    return SIGN.match("发言人a" + roles.norm(suffix))


def independent(items, catalog, i):
    """One unrelated, attributed, value-free item with independent support.

    The caller has validated every reference and measurement. The normal
    product guard still runs on every item after isolation, including
    corrections and the full neighbouring context.
    """
    from meeting_agent.studio import chain_review, claim_guard

    if not 2 <= len(items) <= 8:
        return False
    claim = items[i]
    if len(claim["refs"]) != 1:
        return False
    refs = claim["refs"]
    ref = refs[0]
    if any(ref in x["refs"] for j, x in enumerate(items) if i != j):
        return False
    text = claim["text"]
    if (
        not 14 <= len(text) <= 180
        or claim_sequence.COUNT.search(text)
        or DEPENDENCE.search(text)
        or RELATIVE.search(text)
        or re.search(
            r"[十百千万亿零一二三四五六七八九两](?:年|月|日|号|次|笔|成|倍|家|项|万|亿|元|个|季度|位)",
            text,
        )
    ):
        return False
    source = catalog[ref]
    if not source.get("speaker") or proposition.is_question(source):
        return False
    turns = list(catalog.values())
    local = exchange_check.nearby(turns, {v["id"]: k for k, v in enumerate(turns)}, refs)
    if not predicate_review.bounded(local, refs, text):
        return False
    rows, raw = signed_rows(local, refs, text)
    line = roles.norm(raw)
    signature = roles.norm(next(v["speaker"] for v in rows if v["id"] == ref))
    named = set(claim_sequence.NAMED.findall(line))
    matched = SIGN.match(line)
    if named:
        if not matched or not line.startswith(signature) or named != {signature}:
            return False
        body = line[matched.end() :].lstrip(",:")
    else:
        # Require the actual subject to occur locally. A generic or
        # pronoun-only subject does not distinguish independent statements.
        name = re.match(r"([\u3400-\u9fff]{2,8}?)(?:提出|表示|介绍|说明|认为|宣布|计划|推出)", line)
        if not name:
            return False
        if line.startswith(
            (
                "公司",
                "企业",
                "团队",
                "我们",
                "平台",
                "管理层",
                "集团",
                "客户",
                "目前",
                "现在",
                "各方",
            )
        ) or name[1] not in roles.norm(source["text"]):
            return False
        body = line
    if not body or CARRY.search(body) or proposition.CONTINUES.search(body):
        return False
    # Do not rescue a second rendition of the same proposition simply
    # because the LLM changed the reference number on that rendition.
    terms = claim_sequence.features(body)
    if len(terms) < 4:
        return False
    for j, other in enumerate(items):
        if i == j:
            continue
        related = claim_sequence.features(roles.norm(other["text"]))
        if len(terms & related) >= 0.50 * len(terms):
            return False
    first = claim_guard.ClaimGuard()
    if first.review(text, [source["text"]], draft_answer=True):
        return False
    data = predicate_review.extract(rows, refs, raw)
    if not data:
        return False
    f = data.values
    if (
        f.get("x_support_floor", 0) < 0.30
        or f.get("x_local_average", 0) < 0.55
        or any(
            f.get(k)
            for k in (
                "two_sources",
                "x_lost_speaker",
                "x_unknown_label",
                "x_unquoted_identity",
                "x_asking",
                "x_outside",
            )
        )
    ):
        return False
    path = claim_chain.measure(rows, refs, raw)
    if not path or chain_review.score(path[0], path=True) >= 0:
        return False
    matrix = claim_sequence.compare(rows, refs, raw)
    return bool(matrix and chain_review.score(f | claim_resolution.pool(matrix), path=False) < 0)
