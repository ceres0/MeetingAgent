"""Decide whether a local discrepancy justifies a hold or a second reading.

All thresholds are fixed by the package. An earlier rejection cannot be
changed by the statistical score alone. In particular this code never amends
the displayed wording, citations, transcript or the resolution of a number.
"""

import re

from meeting_agent.studio import (
    assertion_router,
    support_policy,
)
from meeting_agent.studio import (
    premise_map as evidence,
)

VARIANTS = {"compared": "traced", "measured": "careful_trace", "reserved_pair": "narrow_trace"}
GAPS = {"compared": 0.20, "measured": 0.40, "reserved_pair": 0.60}
EXPLAIN = {
    "authorization": (
        "exchange_speaker",
        "改述增加了已确认的分工。原引用里没能定位到被指派的一方和相应决定，请核对实际授权。",
    ),
    "actor": (
        "exchange_speaker",
        "改述的行动方出现在另一位发言人的未引原话中。请核对引文中的做法是否确由该方执行。",
    ),
    "shared": (
        "exchange_speaker",
        "改述合并了多人的观点。按每位发言人分别核对时，部分说法只在一方的原话中出现。",
    ),
    "voice": (
        "exchange_speaker",
        "部分内容有原话可查，但限定到改述署名的发言人后，依据变弱。请核实归属。",
    ),
    "time": ("exchange_join", "原话提到了前后不同阶段。请确认后来的情况是否确实是早先行动的目的。"),
    "link": ("exchange_join", "做法和结果分开能找到相似表述。请确认两者在同一件事中的联系与方向。"),
    "outside": (
        "exchange_credit",
        "部分细节在未引用的发言里更集中。请回看原引用能否独立支持这句话。",
    ),
}


def score(profile):
    from meeting_agent.studio.premise_weights import SUPPORT

    a, b = assertion_router.evaluate(profile.values, *SUPPORT)
    return round(0.30 * a + 0.70 * b, 6)


def limit(profile):
    """Full-sentence disagreement is weaker than a specific competing subject."""
    f = profile.values
    if profile.issue == "time" and not f.get("claim_time"):
        return 0.25
    if profile.issue == "actor" and f.get("top_stranded", 0) >= 0.22 and not f.get("correct_name"):
        return 0.40 if f.get("claim_fixed") else 0.1
    if profile.issue == "shared":
        if (
            f.get("top_dispersion", 0) >= 0.40
            and f.get("top_ownership", 0) <= 0.2
            and (f.get("claim_negative") or f.get("speaker_missing"))
        ):
            return 0.6
        return 1.70
    if profile.issue == "outside" and f.get("top_gain", 0) > 0.22:
        return 1.7
    if profile.issue == "voice" and f.get("mean_ownership", 0) < 0.10:
        return 1.85
    if profile.issue == "link" and f.get("top_reversed", 0) > 0.28 and f.get("claim_goal"):
        return 1.15
    return 2.25


def activated(profile, kind):
    if kind == "appeal":
        return True
    return bool(profile.issue) and (
        profile.issue != "outside" or profile.values.get("unique_words", 0) >= 11 / 85
    )


def cutoff(profile, kind, delta):
    return 0.45 if kind == "appeal" else limit(profile) + delta


def decide(profile, kind, delta, estimate):
    if not activated(profile, kind):
        return False
    bound = cutoff(profile, kind, delta)
    return estimate <= bound if kind == "appeal" else estimate >= bound


def needed(profile, kind):
    return activated(profile, kind)


def adjudicate(profile, kind, delta):
    return needed(profile, kind) and decide(profile, kind, delta, score(profile))


def escalation(profile, delta):
    return adjudicate(profile, "further", delta)


def review(local, refs, text, action, mode, *, strict=False):
    if action and action[1]["route"]["action"] == "withhold":
        return action
    profile = evidence.compare(local, refs, text)
    if not profile:
        return action
    from meeting_agent.studio import relation_witness

    direct = relation_witness.find(local, refs, text)
    if direct:
        channel, marks = direct
    elif escalation(profile, GAPS[mode]):
        channel, marks = profile.issue, list(profile.proof)
    else:
        return action
    code, reason = EXPLAIN[channel]
    return code, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action="withhold",
            check="participant" if code == "exchange_speaker" else "joint",
            detail=reason,
        ),
        review_evidence=marks,
    )


# A claim about what should be attempted is not a statement of completion.
# Never replace the sense of an authorization, completed action or assignment.
INELIGIBLE = re.compile(
    r"\d|[%％]|(?:十|百|千|万|亿)(?:元|人|家|件)|未(?!来)|已(?!经)|否认|否定|纠正|更正|改为|终止|拒绝|暂停|延期|等待|前提|必须先|尚需|保证|一定会|已经|批准|决议|表决|投票|立项|一致|否决|通过了|通过的|达成|负责|授权|验收|签署|投产|完成|交付|执行|不得|禁止|承诺|指派|决定|尘埃落定|实现了|正式|截止|截至|落地了|落地实施|没有|不会|将于|分工|已在|明确|确定|审批|审查|审核|检测|检查|申请|评审|考试|同意|定于|下周|明天|提交|除非|依赖"
)
TENTATIVE = re.compile(r"有潜力|有机会|可以尝试|希望|值得|有望|或许|可能|如果|假如|要是|若能")
WISH = re.compile(
    r"建议|应该|应当|应(?=以|考虑|从|通过|把|注重|增强|重视|聚焦|关注|具备|加强|放在|采取)|有必要|希望|需要"
)
LIST = re.compile(
    r"([三四五六七八九])(?:个|项|类|大|条|种)?(?:关键|重要|主要|核心|基本)?(?:要点|原则|方面|条件|要素|核心|特点|要求|标准|重点|特征)"
)
SUSPEND = re.compile(
    r"撤回|取消|更改|更正|否认|尚未获|终止|未通过|暂停|达不到|未达到|不保证|明确反对|不要|不应|不允许|不建议|不得|禁止|反对|还不能|不具备|暂不|没有决定"
)


def originals(local, refs, text, issue):
    if (
        len(refs) != 1
        or issue not in ("commitment", "modality", "condition", "exchange_condition")
        or not 14 <= len(text) <= 148
    ):
        return None
    source = next((x for x in local if x["id"] == refs[0]), None)
    if not source or not source.get("speaker") or evidence.proposition.is_question(source):
        return None
    if len(source["text"]) < 70 or SUSPEND.search(source["text"]):
        return None
    _, line = support_policy.normalized(local, text)
    line = evidence.roles.norm(line)
    if (
        re.search(
            r"预算|成本|担保|融资|投资额|协议|证书|签约|通过(?:考试|验证|政策|审议|议案|[了的])",
            line,
        )
        or INELIGIBLE.search(line)
        or evidence.NEG.search(line)
        or evidence.ACTUAL.search(line)
    ):
        return None
    return source, line


def substitute(line, issue):
    if issue == "exchange_condition":
        return None
    if issue == "commitment":
        if evidence.END.search(line):
            return None
        if not WISH.search(line[:14]):
            return None
        if line.count("实现") == 1 and WISH.search(line[: line.find("实现")]):
            return [line.replace("实现", word) for word in ("以期", "力求")]
    if line.count("通过") == 1 and TENTATIVE.search(line[: line.find("通过")]):
        return [line.replace("通过", word) for word in ("借助", "利用")]
    return None


def list_support(line, raw):
    if (
        not WISH.search(line)
        or not (a := LIST.search(line))
        or not (b := LIST.search(raw))
        or a[1] != b[1]
    ):
        return False
    size = "一二三四五六七八九".index(a[1]) + 1
    pieces = re.split(r"第[一二三四五六七八九](?:是|个|、|,|点)", raw[b.end() :])
    if len(pieces) != size + 1 or not any(
        t in raw[: b.end()] for t in ("总结", "概括", "认为", "我想", "我的", "我觉得")
    ):
        return False
    # Every enumerated item must carry its own anchor, in the same
    # order. Sharing a list header or count is never enough.
    title = WISH.search(line)
    if not title or title.end() >= a.start():
        return False
    claimed = re.split(r"(?:、|和|及|与)", line[title.end() : a.start()].removeprefix("具备"))
    if len(claimed) != size:
        return False
    for label, item in zip(claimed, pieces[1:], strict=True):
        head = re.split("[,。;]", item, maxsplit=1)[0]
        support = evidence.terms(label) & evidence.terms(head)
        if not support or len(support) * 2 < len(evidence.terms(label)):
            return False
    return True


def reconsider(local, refs, text, issue, secondary):
    if secondary and secondary[1]["route"]["action"] == "withhold":
        return None
    found = originals(local, refs, text, issue)
    if not found:
        return None
    source, line = found
    raw = evidence.roles.norm(source["text"])
    options = substitute(line, issue)
    if issue == "exchange_condition":
        if not list_support(line, raw):
            return None
    elif (
        not options
        or not evidence.ALLOWANCE.search(raw)
        or evidence.END.search(line)
        or re.search("主体|只有.{0,16}才|除非|须满足|取决于|不能保证", raw)
    ):
        return None
    else:
        from meeting_agent.studio.claim_guard import ClaimGuard

        for option in options:
            guard = ClaimGuard()
            if (
                guard.review(option, [source["text"]], draft_answer=True)
                or guard.choice.action != "pass"
            ):
                return None
    profile = evidence.compare(local, refs, text)
    if not profile or profile.issue in ("actor", "outside", "shared", "voice", "time"):
        return None
    f = profile.values
    if (
        f.get("speaker_missing")
        or f.get("low_meaning", 0) < 0.15
        or f.get("letter_keep", 0) < 0.65
        or f.get("reply", 0) < 0.28
        or not adjudicate(profile, "appeal", 0.0)
    ):
        return None
    return issue, dict(
        route=dict(
            mode="auto",
            action="remind",
            check="exchange",
            detail="原话包含观点或建议。请核实这是设想、应满足的要求，还是已经实现的结果。",
        ),
        review_evidence=[p for p in profile.proof if p["cited"]],
    )
