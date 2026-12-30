"""Check whether a sentence silently changes the organization responsible.

Attribution is separate from speaker identity. An issuer may report what
a subsidiary does. Multiple officials of the same firm are compatible.
Compare a free assignment of clause evidence with one fixed issuer.
"""

import re
from collections import Counter

from meeting_agent.studio import (
    byline_check,
    claim_chain,
    claim_sequence,
    meaning,
    participant_evidence,
    predicate_review,
    proposition,
    support_probe,
)

ACTOR = re.compile(r"^(?:公司|本公司|我司|该公司|我们)")
PARTY = re.compile(
    r"(?:^|[，,。!！；;\n])(?:目前|同时|其中|该|本公司|公司|其|我司|我们的|所属|下属|公司下属|公司的|参股|控股|全资){0,3}(?P<actor>子公司|母公司|合营公司|合资公司|分公司|集团公司|控股股东|实际控制人|供应商|承包商|客户方|被投资企业|合作方)(?P<body>[^；;。!！？?]{4,})"
)
DOES = re.compile(
    r"^(?:计划|将会|将|现已|拟|已|正在|完成|负责|承诺|目前|开始|持续|继续|重点|参与|开发|投资|推进|出资|签订|签署|向|为|对|与|在|通过|实施|生产|提供|建设|主导|开展)"
)
REPORTING = re.compile(r"^(?:表示|透露|介绍|指出|称|宣布|说明|提到|强调|确认)(?:了)?[：:]?")
OTHER = re.compile(
    r"多家|各自|分别|不同|各公司|双方|各方|共同|协作|机构间|联合|来自|各企业|对方|分别由|另一|既有|同时有|不同意|前者|后者|一方|另一方|另外一家|关于|提问|询问|涉及|并非|是否|包含|包括以下|举例"
)
PREVENT = re.compile(
    r"代为|委托|授权|合并报表|指派|要求|交易对手|合作关系|合作伙伴|作为|代表|应当|应由|相关方|明确不|不再|未经|尚未|如若|如果|可能|不排除|或将|由其|其所|取决于"
)
NESTED = re.compile(
    r"^(?:将|已|正在|继续|负责)?(?:推进|推动|支持|协助|安排|对|为|让|通过|协调|与|向|配合|督促|要求|落实|跟进)(?:其|下属|该|公司)?(?:母公司|子公司|合营公司|合资公司|分公司|集团公司|控股股东|控股|全资|客户|合作方|供应商)"
)
SEPARATE = re.compile(
    "另外|另有|此外.{0,4}(?:公司|企业)|而言|多方|相较|比较|对比|对于|相比|问及|讨论|谈及|问答"
)
TITLE = re.compile(
    r"董事|经理|总裁|负责|律师|主持|记录|记者|代表|顾问|秘书|投资者|提问|答复|主管|总监|技术总|创始人|联席|首席|分析师|专员|同事|工程师|专家|团队|小组|项目组|处长|科长|部长|财务|法务|研发部|市场部|销售部|采购部|运营部|客服|外部|内部|部门|线上|暂代|嘉宾|^[a-z0-9]{1,2}$"
)
RESET = re.compile(
    r",(?:(?:但|其中|同时|此外|而|以及|现由|并由|改由|由|作为|后续|目前|将由|该|母|子|本|集团|分|上市){0,3})(?:我们|公司|我司|对方|委托方|供应商|承包商|甲方|乙方|客户)"
)
ROLE = re.compile(
    r"^(?:(?:表示|称|宣布|透露|介绍|该|已|将|继续|计划|公司|下属|本公司|的|其|旗下|控股|全资|集团|相关|主要|所|：|:)){0,10}$"
)
OUTPUT = {
    "role": "发言者在介绍另一方的工作。请核对改述中的执行方与原句中的主语。",
    "company": "这几项内容分别更接近不同公司的答复，改述里只写了一家。请逐项核对责任主体。",
    "link": "做法和目的分别更接近不同公司的答复。请核对两者是否确实存在这层联系。",
}


def point(row):
    return proposition.Support(row["id"], 0, len(row["text"])).public()


def leading(line, firms):
    for term in sorted(firms, key=lambda s: (-len(s), s)):
        if term and line.startswith(term):
            return term, line[len(term) :]
    if m := ACTOR.match(line):
        return "", line[m.end() :]
    return None


def nested(rows, org, content):
    """Require an explicit action with aligned content and no competing owner."""
    intro = REPORTING.sub("", content)
    if not DOES.match(intro) or PREVENT.search(intro) or NESTED.match(intro):
        return None
    snippet = re.split("[,;。!?]", intro, maxsplit=1)[0]
    if len(snippet) < 9 or len(snippet) > 200:
        return None
    terms = claim_sequence.features(snippet)
    if len(terms) < 6:
        return None
    for row in rows:
        name = support_probe.alias(row.get("speaker"))[1]
        if org and name != org:
            continue
        raw = participant_evidence.norm(row["text"])
        for m in PARTY.finditer(raw):
            actor, body = m["actor"], m["body"]
            if (
                not DOES.match(body)
                or PREVENT.search(body)
                or any(not v[0].endswith(actor) for v in RESET.finditer(body))
                or re.search("共同|联合|分别|更正|转交", body)
            ):
                continue
            if actor in snippet:
                # Preserve a report *about* the subsidiary. The exception
                # is assigning fulfilment of its promise to the parent.
                prefix = snippet.split(actor, 1)[0].rstrip("的")
                if (
                    ROLE.fullmatch(prefix)
                    or not re.search("履行|承担|兑现|代替", prefix)
                    or not re.search("承诺|职责|义务|订单", body)
                ):
                    continue
            shared = terms & claim_sequence.features(body)
            if len(shared) < 5 or len(shared) < len(terms) * 0.43:
                continue
            if any(phrase in snippet for phrase in (actor + "负责", actor + "计划", actor + "将")):
                continue
            # A later change of responsibility, co-ownership or an
            # independent matching assertion invalidates the inference.
            rest = raw[: m.start()] + raw[m.end() :]
            if len(claim_sequence.features(rest) & shared) >= len(shared) * 0.6 or any(
                len(claim_sequence.features(participant_evidence.norm(v["text"])) & shared)
                >= len(shared) * 0.6
                for v in rows
                if v is not row
            ):
                continue
            if any(
                k in rest for k in ("共同", "更正", "委托", "承担", "转交", "改由", "代为", "并非")
            ):
                continue
            return "role", [point(row)]
    return None


def business(local, refs, text, companies):
    """Two distinct, high-margin assignments are necessary to split an issuer."""
    if len(companies) < 2 or SEPARATE.search(text):
        return None
    atoms = support_probe.atoms(text)
    if len(atoms) < 2 or any(a.names or a.question for a in atoms):
        return None
    nodes = [
        n
        for n in claim_chain.sentences(local, refs)
        if n.cited and not n.asking and byline_check.answer(local[n.turn])
    ]
    if not 2 <= len(nodes) <= support_probe.MAX_NODES:
        return None
    owners = [support_probe.alias(n.who)[1] for n in nodes]
    counts = Counter(k for n in nodes for k in n.pairs)
    matches = []
    for i, a in enumerate(atoms):
        line = support_probe.LEAD.sub("", a.value)
        if len(line) < 4 or len(line) > 150:
            continue
        values = support_probe.score(a, nodes, counts)
        k = support_probe.closest(values, nodes)
        winner = owners[k]
        if not winner or values[k] < 0.25:
            continue
        alternatives = [v for v, x in zip(values, owners, strict=True) if x != winner]
        if not alternatives or values[k] - max(alternatives) < 0.20:
            continue
        shared = claim_sequence.features(line) & nodes[k].pairs
        if (
            (values[k] < 0.42 and len(shared) < 5)
            or len(shared) < 2
            or len({pair for pair in shared if counts[pair] == 1}) < 1
        ):
            continue
        matches.append((i, nodes[k], winner, values[k]))
    candidates = [(a, b) for j, a in enumerate(matches) for b in matches[j + 1 :] if a[2] != b[2]]
    if not candidates:
        return None
    a, b = max(candidates, key=lambda pair: min(pair[0][3], pair[1][3]))
    if max(a[3], b[3]) < 0.42:
        return None
    linked = atoms[b[0]].cause == a[0] or bool(support_probe.OBJECTIVE.search(text))
    return ("link" if linked else "company"), [support_probe.point(local, k[1]) for k in (a, b)]


def inspect(local, refs, text):
    if not predicate_review.bounded(local, refs, text) or not 10 <= len(text) <= 520:
        return None
    rows = [r for r in local if r["id"] in refs and byline_check.answer(r)]
    if not rows:
        return None
    # A verbatim-looking suffix may have lost the subject, e.g. the
    # word for subsidiary ends in the word for company. Keep an
    # independent exact occurrence as a veto of this detector.
    claim = meaning.compact(text)
    if not claim:
        return None
    for row in rows:
        body = meaning.compact(row["text"])
        if claim not in body:
            continue
        if not claim.startswith("公司"):
            return None
        if any(
            not body[: match.start()].endswith(("子", "母", "分", "集团", "合资", "合营"))
            for match in re.finditer(re.escape(claim), body)
        ):
            return None
    line = participant_evidence.norm(text)
    if OTHER.search(line) or byline_check.QUOTED.search(text):
        return None
    firms = {firm for t in rows if (firm := support_probe.alias(t.get("speaker"))[1])}
    if any(TITLE.search(firm) for firm in firms):
        return None
    actor = leading(line, firms)
    if not actor:
        return None
    org, content = actor
    if any(v in content for v in firms) or claim_sequence.NAMED.search(content):
        return None
    if any(PARTY.search(v["text"]) for v in rows):
        if result := nested(rows, org, content):
            return result
    return business(local, refs, line, firms)


def conflict(local, refs, text, strict):
    if not (found := inspect(local, refs, text)):
        return None
    kind, points = found
    link = kind == "link"
    return ("exchange_join" if link else "exchange_speaker"), dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="joint" if link else "participant",
            detail=OUTPUT[kind],
        ),
        review_evidence=points,
    )
