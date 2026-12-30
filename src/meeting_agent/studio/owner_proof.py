"""Compare a stated actor's evidence to the alternative owners in the references.

A byline is not a company. Use explicit voice blocks for bylines and a
separate local, grammatical frame for entity names and measured quantities.
All returned offsets are computed on the original (unmodified) turn.
"""

import re

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    claim_chain,
    claim_limits,
    claim_resolution,
    claim_sequence,
    event_links,
    event_roles,
    meaning,
    predicate_review,
    proposition,
    support_policy,
)
from meeting_agent.studio import (
    participant_evidence as author,
)
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values

BLOCK = re.compile(r"[；;]")
LINE = re.compile(r"[^。！？!?\n；;]+")
START = re.compile(
    r"^((?:发言人|参会者)[a-z])(?:表示|认为|介绍|称|提[到出]|指出|说|强调|建议|主张|说明)"
)
PARTY = re.compile(
    r"^(?P<actor>[一-龥a-z0-9·]{2,9}?(?:集团|公司|银行|分行|团队|事业部|工厂|门店|小组|部门|中心|平台|委员会|分公司))"
)
REPORTED = re.compile(
    r"^(?:(?:发言人|参会者)[a-z](?:认为|表示|提到|指出|说|提出|称|介绍|强调)[,:]?|(?:目前|当前|此前|去年|今年|昨天|本次|其中|现在|据悉|同时|另外|我们)[,:]?)*"
)
UNSPECIFIED = re.compile(
    r"^([这些各上下他其本该某每几哪所有一家我们]+|[零一二三四五六七八九十百千\d]+|上市|不同|本地|其他|所属|当地|国内|国外|多家|国有|投资|创业|客户|保险|独立|控股|合资|领先|合作|总计|管理|项目|大型|关联)(公司|企业|部门|集团|银行|团队|中心|小组|平台)"
)
MOVED = re.compile(
    r"不再|确认|任命|取消|不必|撤销|达成一致|确定|取得|已经|已[经做施通过达]|否决|决定|审批|保证|签订|全体|承诺|拒绝|所有|达成共识|负责"
)
SHARE = re.compile("联合|携手|两家|牵头|代为|委托|双方|共同|收购|控股|旗下|全资|子公司|合作方|代表")


def voices(local, refs, text):
    """Require the evidence for each part to stand without other speakers."""
    from meeting_agent.studio.chain_review import score
    from meeting_agent.studio.claim_guard import ClaimGuard

    if not predicate_review.bounded(local, refs, text):
        return False
    if not 2 <= len(refs) <= 5 or not BLOCK.search(text) or len(text) > 370:
        return False
    if (
        claim_resolution.PROTECTED.search(text)
        or claim_resolution.BARRIER.search(text)
        or MOVED.search(text)
        or meaning._CAUSE_ADDED.search(text)
    ):
        return False
    rows, statement = support_policy.normalized(local, text)
    # Require a high-confidence path diagnosis before disregarding it.
    from meeting_agent.studio import event_check, path_review

    trigger = path_review.decide(local, refs, text)
    if (
        not trigger
        or not trigger[1]
        or getattr(trigger[0], "name", getattr(trigger[0], "kind", "")) != "apart"
    ):
        return False
    direct = claim_resolution.direct(local, refs, text, False)
    if (
        (direct and direct[1]["route"]["action"] == "withhold")
        or event_check.contrast(local, refs, text)
        or claim_limits.moved_period(local, refs, text)
    ):
        return False
    names = {author.norm(u.get("speaker") or "").strip() for u in rows if u["id"] in refs}
    blocks = [block.strip() for block in BLOCK.split(statement)]
    if len(blocks) != len(names) or "" in names:
        return False
    covered = set()
    evidence = []
    for block in blocks:
        head = START.match(author.norm(block))
        if not head or head[1] not in names or head[1] in covered:
            return False
        key = head[1]
        if set(claim_sequence.NAMED.findall(author.norm(block))) != {key}:
            return False
        cited = [
            v
            for v in rows
            if v["id"] in refs and author.norm(v.get("speaker") or "").strip() == key
        ]
        if not cited or any(proposition.is_question(v) for v in cited):
            return False
        stubs = [v["id"] for v in cited]
        catalog = {v["id"]: v for v in cited}
        try:
            check_values([dict(refs=stubs, text=block)], catalog)
        except AgentError:
            return False
        test = ClaimGuard()
        if test.review(block, [v["text"] for v in cited], draft_answer=True) or test.advice:
            return False
        proof = predicate_review.extract(rows, stubs, block)
        thread = claim_chain.measure(rows, stubs, block)
        if not proof or not thread:
            return False
        direct = claim_resolution.direct(rows, stubs, block, False)
        if (direct and direct[1]["route"]["action"] == "withhold") or event_check.contrast(
            rows, stubs, block
        ):
            return False
        v, f = thread[0], proof.values
        if (
            f.get("x_local_average", 0) < 0.4
            or f.get("x_outside", 0) > 0.12
            or any(f.get(w) for w in ("x_lost_speaker", "x_unknown_label", "two_sources"))
            or v.get("chain_avg_similarity", 0) < 0.4
            or v.get("chain_max_voice_cost", 0) > 0.1
        ):
            return False
        covered.add(key)
        evidence.append(f["x_local_average"])
    if sum(evidence) < 0.6 * len(evidence):
        return False
    chain = claim_chain.measure(local, refs, text)
    assessment = predicate_review.extract(local, refs, text)
    tokens = claim_sequence.compare(local, refs, text)
    return bool(
        chain
        and assessment
        and tokens
        and not assessment.values.get("two_sources")
        and max(
            score(chain[0], path=True),
            score(assessment.values | claim_resolution.pool(tokens), path=False),
        )
        < 1.25
    )


def subject(line):
    v = REPORTED.sub("", author.norm(line).strip())
    match = PARTY.match(v)
    if not match or UNSPECIFIED.match(v):
        return ""
    term = match["actor"]
    if not term or len(term) > 12 or not v[len(term) :] or claim_sequence.NAMED.search(term):
        return ""
    return term


def numbers(local, refs, text):
    """A literal amount can be true of one subsidiary and false of another."""
    if not re.search(r"\d", text) or SHARE.search(text) or "?" in author.norm(text):
        return None
    for part in LINE.finditer(text):
        if SHARE.search(part[0]) or proposition.is_question({"text": part[0]}):
            continue
        entity = subject(part[0])
        if not entity:
            continue
        quantities = list(claim_limits.quantities(part[0]))
        if not quantities:
            continue
        for t in local:
            if t["id"] not in refs or entity not in author.norm(t["text"]):
                continue
            for value, *_ in quantities:
                # A repeated measurement may be discussed by several firms.
                if sum(u["text"].count(value) for u in local if u["id"] in refs) != 1:
                    continue
                for m in LINE.finditer(t["text"]):
                    if value not in m[0] or entity in author.norm(m[0]):
                        continue
                    other = subject(m[0])
                    if not other or entity in other or other in entity or SHARE.search(m[0]):
                        continue
                    if (
                        not entity.endswith(other[-2:])
                        or len(re.findall(PARTY.pattern.replace("^", ""), m[0])) > 1
                    ):
                        continue
                    if not re.search(r"\d", value) or author.norm(value) not in author.norm(m[0]):
                        continue
                    if any(
                        q in m[0] or q in part[0]
                        for q in (
                            "并表",
                            "合计",
                            "口径",
                            "合并口径",
                            "代表",
                            "连同",
                            "代管",
                            "协作",
                            "包括",
                        )
                    ):
                        continue
                    if len(set(paths.grams(entity[:-2])) & set(paths.grams(other[:-2]))) == 0:
                        continue
                    # Require a second, explicit header elsewhere in the
                    # quotation. Show both spans in the original coordinates.
                    other_header = next(
                        (
                            z
                            for z in LINE.finditer(t["text"])
                            if entity in author.norm(z[0]) and value not in z[0]
                        ),
                        None,
                    )
                    if other_header:
                        return [
                            proposition.Support(t["id"], s.start(), s.end()).public()
                            for s in (other_header, m)
                        ]
    return None


FIRST = re.compile(
    r"^([一-龥a-z0-9·]{3,13}?)(?:宣布|强调|推出|成立|成立于|计划|通过|致力于|表示|采用|采取|将|要|主张|提出|认为|提供|以|已|在|目前|负责|未|未来|预计|建议|积极|和|是|今年|过去|根据|指出|关注|开展|首次|实现|还|有|为)"
)


def affinity(body, items):
    pairs = claim_sequence.features(body)

    def score(node):
        return claim_chain.similarity(body, node, pairs)

    return max(((score(v), v) for v in items), default=(0, None), key=lambda q: q[0])


def shared_reference(who, other):
    """A short self-reference is ambiguous. Grant no new ownership via an alias."""
    stem = who[: max(2, len(who) - 2)]
    if stem in other:
        return True
    # A shorter abbreviation needs a local self-identification or predicate.
    # Mentioning another party as the grantor does not make it the operator.
    for width in range(2, len(stem)):
        short = who[:width]
        for occurrence in re.finditer(re.escape(short), other):
            suffix = other[occurrence.end() :].removeprefix("方面")
            before = other[: occurrence.start()]
            if (
                before.endswith(("我们", "来自", "代表", "加入")) or not before
            ) and not suffix.startswith(("向我们", "委托我们", "授权我们")):
                if before or re.match(
                    "推出|开展|提供|发布|承担|计划|负责|宣布|决定|采用|将|已", suffix
                ):
                    return True
    return False


def assign(local, refs, text):
    if len(refs) < 2 or len(text) > 350 or "?" in author.norm(text):
        return
    utterances = [v for v in local if v["id"] in refs and not proposition.is_question(v)]
    if len({v.get("speaker") for v in utterances}) < 2:
        return
    statements = None
    for m in LINE.finditer(text):
        full = author.norm(m[0])
        if claim_sequence.NAMED.search(full) or SHARE.search(full) or "发言方" in full:
            continue
        who = subject(full)
        if not who and (prefix := FIRST.match(full)):
            who = prefix[1]
        if (
            not who
            or not 3 <= len(who) <= 12
            or UNSPECIFIED.match(who)
            or who in event_roles.UNCLEAR
        ):
            continue
        if full[len(who) :].startswith(("、", "和", "与", "及", ",")):
            continue
        owner = [v for v in utterances if who in author.norm(v["text"])]
        if len({t.get("speaker") for t in owner}) != 1:
            continue
        declared = author.norm(owner[0].get("speaker") or "").strip()
        if not declared:
            continue
        if statements is None:
            statements = list(claim_chain.sentences(local, refs))
        mine = [u for u in statements if u.cited and u.who == declared and not u.asking]
        others = [
            u
            for u in statements
            if u.cited and u.who and u.who != declared and not u.asking and who not in u.body
        ]
        if not mine or not others or len(statements) > claim_chain.MAX_NODES:
            continue
        if any(shared_reference(who, v.body) for v in others):
            continue
        for part in filter(None, full[len(who) :].split(",")):
            # Stop carrying a subject at a new entity rather than assigning
            # each comma-delimited item to the opening organization.
            leader = part[:4]
            if (
                len(leader) >= 3
                and not any(leader in v.body for v in mine)
                and any(leader in v.body for v in others)
                and not re.search(
                    "^(?:从|实施|用|[将已应并且把以]|通过|提供|负责|同时|利用|希望|支持|推进|推出|应用|促进|提升|开展)",
                    part,
                )
            ):
                break
            stem = event_roles.VOICE.sub("", event_links.NEUTRAL.sub("", part))
            if len(stem) < 5:
                continue
            chunks = [stem]
            if "和" in stem and min(map(len, stem.split("和"))) >= 4:
                chunks = stem.split("和")
            for stem in chunks:
                best, _ = affinity(stem, mine)
                next_, b = affinity(stem, others)
                if b and next_ - best > 0.25 and next_ > 0.45 and best < 0.4:
                    if len(stem) < 4 or len(claim_sequence.features(stem) & b.pairs) < 2:
                        continue
                    cited = next((u for u in mine if who in u.body), None)
                    if not cited:
                        continue
                    # Several companies described by the same byline, or
                    # two witnesses referring to the same employer, can
                    # both be correct. Do not treat a shared name as proof.
                    rival = local[b.turn]
                    if who in author.norm(rival["text"]):
                        continue
                    yield (
                        next_,
                        best,
                        [
                            proposition.Support(
                                local[node.turn]["id"], node.start, node.end
                            ).public()
                            for node in (cited, b)
                        ],
                    )


def substitution(local, refs, text):
    conflicts = list(assign(local, refs, text))
    if len(conflicts) >= 2:
        return max(conflicts, key=lambda v: v[0] - v[1])[2]
    if conflicts and conflicts[0][0] >= 0.6:
        return conflicts[0][2]
    return None
