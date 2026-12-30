"""Separate the act of asking or summarizing from a condition on the business claim.

A complete local declarative residue or an exact unanswered question is
required. Other vetoes and strict checks keep their original disposition.
"""

import re

from meeting_agent.studio import (
    byline_check,
    clause_policy,
    predicate_review,
    proposition,
    support_probe,
)
from meeting_agent.studio import participant_evidence as roles

PRESENT = re.compile(
    r"^(?:那么|那)?(?:如果|假如|若|假设)(?:要|想|让我|需要)?(?:只|仅|简单)?(?:能)?(?:用|以)(?:一|两|几|三|四|五)(?:句话|个词|个字|个关键词|点|句话的方式|个词语)(?:来|去)?(?:简单)?(?:表述|形容|概括|讲|总结|描述|表达|说|归纳|回答|解释|评价)"
)
SAY = re.compile(r"(?:我|我们)(?:个人)?(?:会)?(?:认为|觉得|的看法|想说|想讲|看来)")
UNANSWERED = re.compile(
    r"^(?P<issue>[^,。;!?]{6,56}?)(?:这一问题|的问题|问题)(?:还没|尚未|未见|暂未|还没有|没有|未)(?:得到|获得|给出)?(?:明确|具体|直接)?(?:答复|回答|回应|解答)$"
)
CONSEQUENTIAL = re.compile(
    r"[0-9%]|如何落实|任何|条件|签字|如果|假如|除非|是否|假设|即使|倘若|更正|撤销|确认|否认|前提|决定|分工|授权|承诺|指派|批准|截止|计划|将于|可能|预计|同意|委托|推迟|原定|必须|共同|拒绝|已经|所有人|一致|一定会|负责|只有|一旦|因此|使得|因为|为了|应当|提出|签署|允许|禁止|此前|必须"
)
SEPARATE = re.compile(
    "但|不是|并非|待定|不会|不要|不能|没有|不允许|不再|无法|假设|或许|未必|原来|据说|曾经|原本|曾有|预测|未能|曾经|可能"
)
HOW = re.compile("如何|怎么(?:样)?|怎样")


def statement(row, line):
    if not row.get("speaker") or not byline_check.answer(row):
        return None
    for match in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]?", row["text"]):
        raw = roles.norm(match[0])
        if not (m := PRESENT.match(raw)) or raw.endswith("?"):
            continue
        main = raw[m.end() :].strip(",。: ")
        if CONSEQUENTIAL.search(main) or SEPARATE.search(main):
            continue
        # Only remove a marked way of expressing an opinion. No deletion
        # of scope, subject, number, polarity, tense or sentence ending.
        parts = main.split(",")
        if len(parts) > 2:
            continue
        if len(parts) == 2:
            parts[1] = SAY.sub("", parts[1], count=1) if SAY.match(parts[1]) else parts[1]
        if "".join(parts) == line:
            return proposition.Support(row["id"], match.start(), match.end())
    return None


def gap(local, refs, line):
    if len(refs) != 1 or local[-1]["id"] != refs[0]:
        return None
    row = local[-1]
    if not proposition.is_question(row) or not row.get("speaker"):
        return None
    source = roles.norm(row["text"])
    if len(source) > 85 or source.count("?") != 1 or not source.endswith("?"):
        return None
    phrase = UNANSWERED.fullmatch(line)
    if not phrase:
        return None
    query = phrase["issue"]
    if not HOW.search(query) or not HOW.search(source):
        return None
    if HOW.sub("如何", source[:-1]) != HOW.sub("如何", query):
        return None
    return proposition.Support(row["id"], 0, len(row["text"]))


def reconsider(local, refs, text, issue, secondary):
    if (
        issue not in ("condition", "question")
        or not predicate_review.bounded(local, refs, text)
        or secondary
        and secondary[1]["route"]["action"] == "withhold"
    ):
        return None
    line = proposition.plain(text)
    if not 8 <= len(line) <= 80 or CONSEQUENTIAL.search(line) or re.search("[,。;!?：:]", line):
        return None
    if issue == "question" and (p := gap(local, refs, line)):
        return clause_policy.warning(
            issue, "引用到这里以提问结束。请查找后续答复，不能推断该事项仍在讨论。", p
        )
    if issue != "condition" or SEPARATE.search(line):
        return None
    rows = proposition.cited_rows(local, refs)
    if not rows or len(rows) != len(refs) or len({r.get("speaker") for r in rows}) != 1:
        return None
    for r in rows:
        if p := statement(r, line):
            return clause_policy.warning(
                issue, "限定词修饰了概括方式。保留为个人观点，请结合原句确认是否另有条件。", p
            )
    return None


LOW_STAKES = re.compile("具备|能够提供|可以提供|拥有")
RIVAL = re.compile(
    "委托|分别|公司|集团|合作方|子公司|控股|供应商|也有|竞争对手|投资方|客户方|联合|代销|代工|生产|转让|派出|发包|承担|为其|承接|出资|表示"
)
IDENTIFIER = re.compile(
    r"第[一二三四五六七八九十0-9]{1,3}代(?:[a-z0-9]{2,16}|[一-鿿]{2,8}(?:系统|产品|平台))|[a-z]{2,15}[0-9]+(?:[.][0-9]+)?|[“「][^”」]{4,14}[”」]"
)
PARTY = re.compile(r"^([一-鿿a-z]{2,12}?)(?=在|拥有|提供|具备|能为|已能|具有|可为)")
DENY = re.compile(
    r"对方|尚未|据说|你们|本司|我们公司|与其|他们|服务商|该品牌|合作伙伴|另一|不同意|不具备|无法提供|并非|不是|不同企业"
)


def collaborative(local, refs, text, note):
    """Two adjacent replies can describe one product from different angles."""
    from meeting_agent.studio import ownership_review

    if (
        not note
        or note[1]["route"]["mode"] != "auto"
        or note[1]["route"]["detail"] != ownership_review.MESSAGES["owner"][1]
    ):
        return False
    if (
        not 3 <= len(refs) <= 5
        or not 18 <= len(text) <= 105
        or not LOW_STAKES.search(text)
        or CONSEQUENTIAL.search(text)
        or RIVAL.search(text)
    ):
        return False
    loc = {v["id"]: i for i, v in enumerate(local)}
    p, q = sorted(note[1]["review_evidence"], key=lambda r: loc[r["ref"]])
    i = loc[p["ref"]]
    if i < 1 or loc[q["ref"]] != i + 1:
        return False
    query, left, right = local[i - 1 : i + 2]
    if (
        not proposition.is_question(query)
        or not byline_check.answer(left)
        or not byline_check.answer(right)
    ):
        return False
    # No competing or explicit issuer on the actual bylines.
    if any(support_probe.alias(t.get("speaker"))[1] for t in (left, right)):
        return False
    if any(not t.get("speaker") for t in (query, left, right)):
        return False
    if not (m := PARTY.match(roles.norm(text))):
        return False
    subject = m[1]
    if (
        subject in ("我们", "公司", "客户", "大家", "团队", "目前", "企业")
        or subject not in roles.norm(query["text"])
        or not re.match(
            r"^(?:在[^,。;?]{2,16}(?:领域|方面),)?"
            + re.escape(subject)
            + "(?:在|拥有|提供|具备|具有|提出)",
            roles.norm(left["text"]),
        )
    ):
        return False
    x, y = roles.norm(left["text"]), roles.norm(right["text"])

    def identifiers(s):
        return {
            q
            for clause in re.split("[。;?!]", s)
            if "我们" in clause and not DENY.search(clause)
            for q in IDENTIFIER.findall(clause)
        }

    # Shared subject AND matching product/version. General domain terms
    # (such as AI or car) cannot qualify on their own.
    return bool(identifiers(x) & identifiers(y))


def single_estimate(local, refs, text, issue):
    """Do not escalate an existing, grounded estimate warning by word overlap.

    A single literal quantity and a verified source pointer are required.
    Bounds, ranges, multiple metrics and any existing veto stay protected.
    """
    from meeting_agent.studio import quantity_limit
    from meeting_agent.studio.release_policy import choose

    if not issue or len(refs) != 1 or len(text) > 100 or issue[1]["route"]["mode"] != "auto":
        return False
    row = next((r for r in local if r["id"] == refs[0]), None)
    if not row or not byline_check.answer(row):
        return False
    original = row["text"]
    numbers = r"\d+(?:[.．]\d+)?"
    if len(re.findall(numbers, original)) != 1 or re.findall(numbers, text) != re.findall(
        numbers, original
    ):
        return False
    choice = choose(original, text, strict=False)
    if choice.issue != "qualifier_bound" or choice.action != "remind" or not choice.span:
        return False
    i, j = choice.span
    if original[i:j] not in ("约", "大约", "大概", "约为", "左右", "大致"):
        return False
    token = issue[1]["review_evidence"][0]
    return (
        token["start"] <= i < j <= token["end"]
        and len(list(quantity_limit.mentions(text))) == 1
        and not re.search(
            r"低于|高于|少于|大于|以上|以下|超过|上限|下限|至少|至多|不等于|逾|不足", original
        )
    )


def amount_policy(local, refs, text, strict):
    from meeting_agent.studio import quantity_limit

    signal = quantity_limit.assess(local, refs, text, strict)
    if not signal or single_estimate(local, refs, text, signal):
        return None
    # The older verifier classified missing quantities as a weak citation
    # even when the exact span was present. Explain the lost bound instead.
    return "qualifier_bound", signal[1]
