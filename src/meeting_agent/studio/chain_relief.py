"""Evidence necessary to reduce a full-turn veto to a visible notice.

All projections are rescored in memory. They cannot add a citation, supply
positive text from the neighborhood or become the evidence the user sees.
"""

import re

from meeting_agent.studio import (
    claim_chain as chain,
)
from meeting_agent.studio import (
    claim_limits,
    meaning,
    path_review,
    predicate_review,
    proposition,
    relations,
    support_scope,
)
from meeting_agent.studio import (
    claim_resolution as prior,
)
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import (
    predicate_relief as proof,
)

SENSITIVE = re.compile(
    "签字|签约|审批|审议|决议|通过了|批准|投票|表决|生效|备案|退款|验收|支付|任命|决定了|确定了|"
    "已(?:经|经由|完成|实施|确认|支持|上线|通过)|正式|一致|否决|同意|撤回|更正|承诺|授权|合同|不再需要|未经"
)
OPTION = re.compile("有没有|有无|是否有|是否")
RANGE = re.compile("几乎|差不多|接近于|基本上|大约|可能每|大概|偶尔|多数时候|通常|往往")
FORMAL = re.compile(
    "决议|审议|批准|审核|验收|审查|决策|协议|同意|投票|考核|认证|获准|法案|评审|审计|流程通过|审查通过|批准通过|通过率|签署"
)
INTERROGATIVE = re.compile(r"如何|怎样|哪几|哪些|什么|为何|为什么|能否|是否|可否|有无")
METHOD = re.compile(r"通过(?!了|后|的|与否|$|[。；，,;?？])(?=[^，,。；;]{3,})")
REASONS = {
    "statement": "提问前后还有单独的陈述。请对照高亮的原话，确认改写没有把疑问当成事实。",
    "question": "改写保留了原问题的问法。这里只能确认提问的内容，不能作为问题的答案。",
    "option": "两处都在比较可能的选项。请确认原话中的疑问没有被改成肯定或否定判断。",
    "means": "这里的措辞可能在介绍一种办法。请核对原话中的预期、做法和实际进展。",
}


def point(local, source):
    return proposition.Support(local[source.turn]["id"], source.start, source.end)


def clear(rows, refs, statement):
    from meeting_agent.studio.claim_guard import ClaimGuard

    sources = [r["text"] for r in rows if r["id"] in refs]
    guard = ClaimGuard()
    if guard.review(statement, sources, draft_answer=True):
        return False
    check = path_review.decide(rows, refs, statement)
    return not (check and check[1])


def variant(issue, text, sources):
    """Retain a question as a question and a method as a method, never invent one."""
    if issue == "polarity":
        changes = sum(len(OPTION.findall(s)) for s in sources)
        if (
            changes
            and changes == len(OPTION.findall(text))
            and any("有没有" in s or "有无" in s for s in sources)
            and "是否" in text
            and not any(
                meaning._NEG.search(OPTION.sub("", s))
                for v in [*sources, text]
                for s in chain.paths.SEGMENT.findall(meaning.clean(v))
                if OPTION.search(s)
            )
        ):
            return "option", lambda s: OPTION.sub("是否", s)
    if issue == "modality" and METHOD.search(text):
        if all(not FORMAL.search(s) for s in [*sources, text]):
            return "means", lambda s: METHOD.sub("借助", s)
    return None


FREQUENCY = re.compile(
    r"(?:几乎|差不多|基本上?|通常|大概|大约|接近|可能|多半|一般)?每(?:一|个|一个)?(?:工作日|交易日|星期|礼拜|季度|周|年|月|天|日|季)"
)


def periods(text):
    for m in FREQUENCY.finditer(text):
        name = m[0][m[0].index("每") :].replace("个", "").replace("一", "")
        name = name.replace("礼拜", "周").replace("星期", "周").replace("天", "日")
        yield name, not m[0].startswith("每")


def frequency(local, refs, text):
    fixed = {k for k, qualified in periods(text) if not qualified}
    return any(
        uncertain and k in fixed
        for u in local
        if u["id"] in refs
        for k, uncertain in periods(u["text"])
    )


def permit(local, refs, text, issue, analysis):
    if (
        not analysis
        or len(text) > 225
        or len(refs) > 4
        or SENSITIVE.search(text)
        or prior.PROTECTED.search(text)
        or prior.BARRIER.search(text)
        or proof.QUOTES.search(text)
        or claim_limits.moved_period(local, refs, text)
        or prior.direct(local, refs, text, False)
    ):
        return None
    f, path, details = analysis
    if (
        f.get("chain_avg_voice_cost", 0) > 0.03
        or f.get("chain_max_outside", 0) > 0.18
        or f.get("chain_max_moved_name")
        or f.get("chain_max_added_decision")
        or f.get("chain_max_added_completed")
        or any(not u.cited for u in path)
    ):
        return None

    def result(reason, source=None):
        # Highlight only unmodified, cited source sentences.
        anchor = point(
            local, source or path[max(range(len(path)), key=lambda j: details[j]["similarity"])]
        )
        return reason, anchor

    quoted = [r["text"] for r in local if r["id"] in refs]
    # A modifier matters on the matched event, not just anywhere in the turn.
    if any(RANGE.search(local[u.turn]["text"][u.start : u.end]) for u in path):
        return None
    if frequency(local, refs, text):
        return None
    if len(refs) == 1 and issue == "modality":
        row = next(u for u in local if u["id"] == refs[0])
        if anchor := support_scope.view(text, row):
            return "statement", anchor
    if issue in ("question", "exchange_position"):
        words = INTERROGATIVE.findall(text)
        if (
            words
            and len(refs) == 1
            and len(text) <= 95
            and not (
                meaning._PLEDGE.search(text)
                or proof.ACTION.search(text)
                or meaning._DONE.search(text)
            )
            and not re.search("负责|结果|已经|最终|导致|因此|目的|是因为", text)
        ):
            for s in path:
                original = local[s.turn]["text"][s.start : s.end]
                if (
                    re.search("[？?]", original)
                    and all(w in original for w in words)
                    and (
                        meaning.compact(text) in meaning.compact(original)
                        or (
                            len(words) == 1
                            and words[0] in ("如何", "怎样", "为何", "为什么")
                            and meaning.compact(text).split(words[0])[-1]
                            in meaning.compact(original).split(words[0])[-1]
                            and len(meaning.compact(text).split(words[0])[-1]) >= 4
                            and chain.align.subsequence(
                                meaning.compact(text), chain.align.index(meaning.compact(original))
                            )
                            == 1
                        )
                    )
                ):
                    return result("question", s)
        if len(refs) == 1 and len(text) < 120:
            row = next(u for u in local if u["id"] == refs[0])
            speaker = (row.get("speaker") or "").strip()
            # A topic-only heading can repeat a question. Do not treat a
            # full assertion with similar vocabulary as preserved speech.
            if speaker and text.startswith(speaker):
                topic = re.fullmatch(
                    r"(?:提到|提及|询问|问到|问及)([^。；，,;？！!？]{5,45})[。？]?",
                    text[len(speaker) :],
                )
                if topic and not (
                    meaning._STATUS.search(topic[1])
                    or proof.ACTION.search(topic[1])
                    or meaning._PLEDGE.search(topic[1])
                    or meaning._NEG.search(topic[1])
                    or meaning._COND.search(topic[1])
                    or re.search(
                        "是|能|需要|应该|具有|确认|指出|成立|获得|推动|将|要求|要做|结果|增长|增加|减少|成功|失败|有效|达成|实现|证明|可能|可以|没有",
                        topic[1],
                    )
                ):
                    claim = meaning.compact(topic[1])
                    for s in path:
                        original = local[s.turn]["text"][s.start : s.end]
                        if (
                            re.search("[?？]", original)
                            and claim
                            and re.search(r"的[一-龥]{2,8}$", claim)
                            and chain.align.subsequence(
                                claim, chain.align.index(meaning.compact(original))
                            )
                            == 1
                        ):
                            return result("question", s)
        if issue == "question":
            return None
    if issue == "exchange_position":
        if any(s.asking for s in path) or f.get("chain_support", 0) < 0.38:
            return None
        projected = []
        changed = False
        for row in local:
            if row["id"] not in refs:
                projected.append(row)
                continue
            words = row["text"]
            matches = list(chain.SENTENCE.finditer(words))
            if "".join(m[0] for m in matches).strip() != words.strip():
                return None
            keep = [m[0] for m in matches if not re.search("[?？]", m[0])]
            if not keep:
                return None
            changed = changed or len(keep) != len(matches)
            projected.append(dict(row, text="".join(keep)))
        if (
            changed
            and clear(projected, refs, text)
            and proof.compatible("。".join(roles.norm(u) for u in quoted), roles.norm(text))
        ):
            return result("statement")
        return None
    if len(quoted) != 1 or issue not in ("modality", "polarity", "commitment"):
        return None
    if issue == "commitment":
        if (
            f.get("chain_support", 0) >= 0.6
            and f.get("chain_min_focus", 0) >= 0.4
            and not meaning._PLEDGE.search(text)
            and not proof.ACTION.search(text)
            and relations._ACHIEVED.findall(text) == ["实现"]
            and not re.search("实现了|已实现|得以实现|成功实现|终于实现|已经", text)
            and not meaning._HEDGE.search(quoted[0])
            and "达到" in quoted[0]
            and "目的" in quoted[0]
            and METHOD.search(text)
        ):
            # Check equivalence of the same stated objective, not completion.
            goal = meaning.compact(text.split("实现", 1)[1])
            if (
                len(goal) >= 3
                and goal + "的目的" in meaning.compact(quoted[0])
                and clear(local, refs, text.replace("实现", "以期实现"))
            ):
                return result("means")
        return None
    alt = variant(issue, text, quoted)
    if not alt:
        return None
    reason, change = alt
    sample = [dict(u, text=change(u["text"])) if u["id"] in refs else u for u in local]
    if (
        clear(sample, refs, change(text))
        and f.get("chain_support", 0) >= 0.40
        and proof.compatible(roles.norm(change(quoted[0])), roles.norm(change(text)))
    ):
        return result(reason)
    return None


def check(local, refs, text, issue):
    if not predicate_review.bounded(local, refs, text):
        return None
    analysis = chain.measure(local, refs, text)
    return permit(local, refs, text, issue, analysis)
