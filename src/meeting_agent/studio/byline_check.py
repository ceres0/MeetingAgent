"""Reject a switch of a named speaker or employer with a competing local witness."""

import re

from meeting_agent.studio import (
    assertion_paths,
    claim_chain,
    claim_sequence,
    participant_evidence,
    predicate_review,
    proposition,
    support_policy,
    support_probe,
)

IDENTIFIED = re.compile(r"^(?P<who>[\u3400-\u9fff·]{2,5})\((?P<org>[^()]{2,32})\)")
HEAD = re.compile(
    r"^(?P<who>(?:发言人|参会者|提问(?:者)?|答复人)[a-z])(?:\((?P<org>[^()]{2,32})\))?"
)
ASKING = re.compile(r"^(?:提问|主持人|记者|分析师|提问方)|[?？]\s*$")
REPORT = re.compile(
    r"刚才|曾经|他们|提到过|转述|指出过|答复过|代为|表示过|对方|共同声明|据.{2,12}称|引述|先前|回答过|援引|转达"
)
RELATION = re.compile(
    r"如果|可能与|供应商|子公司|收购|投资方|委托|转让|控股|合资|合作|希望|关于|联合|关联|伙伴|客户|股东|竞品|比较|双方|代理|截至|持有"
)
DECLARATION = re.compile(
    r"^(?:表示|指出|说明|确认|强调|认为|解释|宣布|计划|已经|提供|采用|完成|目前|将|已|正|仍|拟|的|在|推出|负责|提出)"
)
QUOTED = re.compile(r"[「」『』]|(?:说|提到|表示)[：:][“\"]")
BLOCK = re.compile(r"[^。;!?]+")
ASKLIST = re.compile(
    r"(?:分别|共同)?(?:就|针对|围绕|对).{4,128}(?:提出了?(?:相关)?问题|进行了?提问|提问|询问)$"
)


def answer(row):
    return not (ASKING.search(row.get("speaker") or "") or proposition.is_question(row))


def counter(local, refs, statement):
    """A label or name alone is never evidence that two views disagree."""
    if not predicate_review.bounded(local, refs, statement):
        return None
    rows, text = support_policy.normalized(local, statement)
    text = participant_evidence.norm(text)
    people = {}
    corporations = {}
    for k, v in enumerate(rows):
        who, org = support_probe.alias(v.get("speaker"))
        if not who:
            continue
        people.setdefault(who, []).append(k)
        if org:
            corporations.setdefault(org, []).append(k)
    cited = {k for k, t in enumerate(rows) if t["id"] in refs}
    if len(people) < 2 or not (
        corporations or ("发言人" in text or "提问" in text or "参会者" in text or "答复人" in text)
    ):
        return None
    # If a label is overloaded across participants, refuse to equate them.
    if any(len({rows[k].get("speaker") for k in indices}) > 1 for indices in people.values()):
        return None

    def attributed(indices, term):
        return any(term in participant_evidence.norm(rows[k]["text"]) for k in indices)

    def mark(k):
        row = rows[k]
        return {
            "ref": row["id"],
            "kind": "anchor",
            "cited": k in cited,
            "start": 0,
            "end": len(row["text"]),
        }

    # A direct quote can be accurate while the affiliation attached to its
    # byline was changed. Check the introductory byline, never the quotation.
    head = HEAD.match(text) or IDENTIFIED.match(text)
    if head and head["org"] in corporations and head["who"] in people and len(corporations) >= 2:
        who, firm = head["who"], head["org"]
        eligible = [k for k in people[who] if k in cited and answer(rows[k])]
        intro = text[head.end() :]
        if (
            eligible
            and support_probe.alias(rows[eligible[0]].get("speaker"))[1]
            and not set(people[who]) & set(corporations[firm])
            and re.match(r"^(?:说|表示|确认|指出|提到|说明|强调|认为|解释|宣布|提出|:)", intro)
        ):
            second = next((k for k in corporations[firm] if k in cited), corporations[firm][0])
            return "organization", [mark(eligible[0]), mark(second)]
    if QUOTED.search(text):
        return None
    for m in BLOCK.finditer(text):
        line = m[0].lstrip(",")
        if REPORT.search(line):
            continue
        multi = support_probe.INTRO.match(line)
        if multi and len(group := set(support_probe.speak(multi))) > 1 and group <= people.keys():
            known = sorted(
                {k for name in group for k in people[name] if k in cited and answer(rows[k])}
            )
            if not known:
                continue
            for name in sorted(group):
                candidates = people[name]
                if any(k in cited for k in candidates) or attributed(cited, name):
                    continue
                # One signer has only asked questions in this meeting.
                if (
                    all(not answer(rows[k]) for k in candidates)
                    and not support_probe.SPEAK.search(line[multi.start("what") :])
                    and not re.search(r"提问|提出了?(?:相关)?问题|询问|想问|是否", line)
                ):
                    return "role", [mark(known[0]), mark(candidates[0])]
        elif HEAD.match(line) and "分别" in line and ASKLIST.search(line):
            labels = line[: line.index("分别")]
            names = support_probe.expand(labels)
            if len(set(names)) < 2 or not set(names) <= people.keys():
                continue
            conflicting = sorted(
                {
                    k
                    for n in names
                    if all(answer(rows[x]) for x in people[n])
                    for k in people[n]
                    if k in cited
                }
            )
            if len(conflicting) >= 2 and not any(attributed(cited, n) for n in names):
                return "question", [mark(k) for k in conflicting[:2]]

        if len(corporations) < 2 or RELATION.search(line):
            continue
        signature = HEAD.match(line) or IDENTIFIED.match(line)
        firm = None
        if signature and signature["org"] in corporations:
            firm = signature["org"]
            body = line[signature.end() :]
            who = signature["who"]
            if (
                who not in people
                or not DECLARATION.match(body)
                or not any(support_probe.alias(rows[k].get("speaker"))[1] for k in people[who])
            ):
                continue
            if not set(people[who]) & set(corporations[firm]) and any(
                k in cited for k in people[who]
            ):
                other = next(k for k in people[who] if k in cited)
                if not answer(rows[other]):
                    continue
                return "organization", [mark(other), mark(corporations[firm][0])]
        else:
            names = [name for name in corporations if line.startswith(name)]
            if len(names) != 1:
                continue
            firm = names[0]
            body = line[len(firm) :]
        if any(entity in body for entity in corporations) or attributed(cited, firm):
            continue
        words = assertion_paths.words(DECLARATION.sub("", body, count=1))
        pairs = claim_sequence.features(words)
        if len(pairs) < 5:
            continue
        witnesses = []
        for node in claim_chain.sentences(rows, refs):
            if (
                node.cited
                and not node.asking
                and answer(rows[node.turn])
                and support_probe.alias(node.who)[1]
            ):
                witnesses.append((claim_chain.similarity(words, node, pairs), node))
        if not witnesses:
            continue
        top, hit = max(witnesses, key=lambda x: x[0])
        sibling = max((s for s, n in witnesses if n.turn in corporations[firm]), default=0.0)
        if (
            hit.turn not in corporations[firm]
            and (DECLARATION.match(body) or (len(words) >= 8 and words in hit.body))
            and top >= 0.68
            and top - sibling >= 0.36
            and len(pairs & hit.pairs) >= 5
            and not REPORT.search(hit.body)
        ):
            rival = next((k for k in corporations[firm] if k in cited), corporations[firm][0])
            return "organization", [support_probe.point(rows, hit), mark(rival)]
    return None


def direct(local, refs, text, strict):
    got = counter(local, refs, text)
    if not got:
        return None
    kind, points = got
    message = {
        "role": "多位署名里有一位只在提问，主要答复来自别人。请分别核对是谁作了说明。",
        "question": "这段改述把多位作答人列成提问人。请回看问题和答复各自的署名。",
        "organization": "改述中的机构与原话署名或行动出处不同。请对照机构和具体做法，不能只看两段是否都谈到了这个话题。",
    }
    return "exchange_speaker", dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="participant",
            detail=message[kind],
        ),
        review_evidence=points,
    )
