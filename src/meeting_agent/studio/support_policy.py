"""Cautious two-way selection for answer evidence, independent of any model provider.

An additional veto requires a local contrast. A previous veto may only
become a warning on a much smaller surface with affirmative evidence.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import (
    assertion_paths,
    assertion_proofs,
    assertion_router,
    clause_trace,
    participant_evidence,
    proposition,
    support_alignment,
    support_conflicts,
)

RISK = re.compile(
    r"是否|假设|若|除非|已经|改为|撤回|不再|反而|早已|已确定|此前|前提下|已将|由此|证实|应当|所以|推断|表明|意在|从而|以致|实际控制|旨在|意图|决定|促成|承诺|担任|仍在考虑|达成共识|各方|负责|分工"
)
CONDITION = re.compile(
    r"前提|若(?!干)|才[能可会]|如果|除非|一旦|否则|须待|仅当|前置|有条件|在.{1,12}之后"
)
ALIAS = re.compile(r"发言人[A-Z]|参会者[A-Z]")
CUSTOMER = re.compile(r"子公司|母公司|集团|供应商|经销商|控股|分公司|全资")
ROLE = frozenset(
    [
        "提问方",
        "答复方",
        "回答方",
        "主持人",
        "提问者",
        "发言人",
        "公司",
        "嘉宾",
        "记者",
        "其他",
        "不详",
        "未知",
    ]
)


@dataclass(frozen=True)
class Review:
    fields: dict
    points: list
    channel: str
    proof: object = None
    hard: bool = False


def normalized(local, text):
    """Map only exact, unambiguous speaker prefixes. Do not edit any cited body or offsets."""
    roster = list(dict.fromkeys((t.get("speaker") or "").strip() for t in local))
    if (
        not roster
        or len(roster) > 26
        or any(not n or n in ROLE for n in roster)
        or len(set(map(participant_evidence.norm, roster))) != len(roster)
    ):
        return local, text
    if any(not re.fullmatch(r"[\u3400-\u9fff·]{2,5}", v) for v in roster):
        return local, text
    if ALIAS.search(text) or any(ALIAS.search(t["text"]) for t in local):
        return local, text
    names = {n: "发言人" + chr(65 + i) for i, n in enumerate(roster)}
    # Do not silently resolve an author mentioned in someone else's turn
    # or change an ordinary noun which matches a participant by chance.
    if any(n in t["text"] for n in roster for t in local):
        return local, text
    candidates = re.compile(
        r"(^|[。;；，,！？!?\n]\s*)("
        + "|".join(map(re.escape, sorted(roster, key=lambda x: -len(x))))
        + ")"
    )

    def replace(match):
        if support_alignment.PREFIX.match(text, match.end()):
            return match[1] + names[match[2]]
        return match[0]

    changed = candidates.sub(replace, text)
    if changed == text or len(changed) > 800 or any(n in changed for n in roster):
        return local, text
    return [r | {"speaker": names[r["speaker"].strip()]} for r in local], changed


def independent(quoted, raw):
    # Exclude every conditional sentence before checking the restatement.
    # A partial clause inside a condition is not independent evidence.
    if len(quoted) != 1:
        return False
    plain = []
    for part in proposition.SEGMENT.finditer(quoted[0]["text"]):
        folded = participant_evidence.norm(part[0])
        if not (CONDITION.search(folded) or proposition.SUSPEND.search(folded)):
            plain.append(assertion_paths.words(folded))
    claim = assertion_paths.words(raw)
    return bool(
        plain
        and len(claim) >= 8
        and support_alignment.subsequence(claim, support_alignment.index("".join(plain))) >= 0.85
        and set(claim).difference("".join(plain)) <= set("且和与并的有为是部分及")
    )


def stand_alone_method(raw, quoted):
    # Recover an isolated restatement of an input to a decision, not a
    # new causal link between a method in one turn and an outcome in another.
    if clause_trace.CHANGE.search(raw) or assertion_paths.DUTY.search(raw):
        return False
    segments = [v for v in support_alignment.PARTS.findall(raw) if clause_trace.MEDIUM.search(v)]
    if len(segments) != 1:
        return False
    equivalent = re.compile("基于|根据|依据|依照")
    phrase = equivalent.sub("根据", segments[0])
    if "根据" not in phrase:
        return False
    left, right = phrase.split("根据", 1)
    if min(len(left), len(right)) < 3:
        return False
    for item in quoted:
        for part in proposition.SEGMENT.finditer(item["text"]):
            v = equivalent.sub("根据", participant_evidence.norm(part[0]))
            if v.count("根据") != 1 or CONDITION.search(v) or RISK.search(v):
                continue
            first, second = v.split("根据")
            # In Chinese the predicate can follow the explained inputs.
            # Require an unbroken subject and the exact trailing predicate.
            target = re.sub(r"[及和与、]", "", right)
            if (
                set(target) - set(second)
                or support_alignment.subsequence(target, support_alignment.index(second)) < 0.88
            ):
                continue
            if left in first:
                return True
            ending = second.rstrip("。! ")
            if any(
                first.endswith(left[:k]) and ending.endswith(left[k:])
                for k in range(3, len(left) - 1)
            ):
                return True
    return False


def potential(existing, local, refs, text, f):
    """A reversible release needs positive support, never a low risk score alone."""
    code, _ = existing
    if code not in ("exchange_join", "exchange_position", "exchange_condition"):
        return None
    raw = participant_evidence.norm(text).strip()
    turns = [t for t in local if t["id"] in refs]
    if code == "exchange_position" and raw.endswith("?"):
        for t in turns:
            # Preserve the exact wording and terminal question mark. A
            # paraphrased assertion or speaker prefix cannot use this path.
            if t["text"].rstrip().endswith(("?", "？")) and t["text"].rstrip().endswith(
                text.strip()
            ):
                a = t["text"].rstrip()
                start = len(a) - len(text.strip())
                prefix = a[:start].rstrip()
                if prefix.endswith("关于"):
                    prefix = prefix[:-2].rstrip()
                if not prefix or prefix[-1] in "。？！?!":
                    return proposition.Support(t["id"], start, len(a))
        return None
    if (
        not f
        or len(raw) > 210
        or RISK.search(raw)
        or any(
            f.get(k)
            for k in (
                "misplaced",
                "x_upgraded",
                "x_does_report",
                "x_unknown_label",
                "typed_assignment",
                "x_cross_target",
                "novel_duty",
                "novel_negative",
            )
        )
        or f.get("x_outside", 0) > 0.12
        or f.get("x_asks", 0) > 0.28
        or f.get("answer", 0) < 0.46
        or f.get("x_local_average", 0) < 0.60
    ):
        return None
    quoted = proposition.cited_rows(local, refs)
    if not quoted:
        return None
    joined = " ".join(participant_evidence.norm(t["text"]) for t in quoted)
    if CUSTOMER.search(joined) and set(CUSTOMER.findall(joined)) != set(CUSTOMER.findall(raw)):
        return None
    if set(clause_trace.CONCEPT.findall(raw)) - set(clause_trace.CONCEPT.findall(joined)):
        return None
    if (f.get("x_edge_switch") and f.get("x_backward")) or re.search(
        "不考虑|不含|除去|不计入|不包括|除外|限定", joined
    ):
        return None
    if clause_trace.MEDIUM.search(raw) or clause_trace.CHANGE.search(raw):
        # A method and an effect have to belong to the same evidence
        # sequence. Each side being independently common is insufficient.
        if (f.get("x_source_switch") and not stand_alone_method(raw, quoted)) or f.get(
            "x_support_floor", 0
        ) < 0.55:
            return None
    if (code == "exchange_condition" or CONDITION.search(joined)) and not (
        CONDITION.search(raw)
        or re.search(r"(?:取决于|视.{1,12}而定|.{2,12}时考虑)", raw)
        or (
            code == "exchange_condition"
            and independent(quoted, raw)
            and f.get("x_support_floor", 0) >= 0.78
        )
    ):
        return None
    # Use an original span, even if this restatement draws on several
    # cited turns. All other original references are retained by the API.
    tokens = set(assertion_paths.grams(raw))

    def coverage(t):
        return len(tokens & set(assertion_paths.grams(participant_evidence.norm(t["text"]))))

    chosen = max(quoted, key=coverage)
    if coverage(chosen) < 3:
        return None
    return proposition.Support(chosen["id"], 0, len(chosen["text"]))


def assess(local, refs, text, existing=None):
    if not (
        4 <= len(local) <= 25
        and 1 <= len(refs) <= 5
        and len(set(refs)) == len(refs)
        and set(refs) <= {r["id"] for r in local}
        and len(text) <= 800
        and len({t.get("part") for t in local}) == 1
        and all(len(t["text"]) <= 1000 for t in local)
        and sum(len(t["text"]) for t in local) <= 7200
    ):
        return None
    held = existing and existing[1]["route"]["action"] == "withhold"
    if held:
        proven = assertion_proofs.corroborate(existing, local, refs, text)
        if proven:
            return Review({}, [], "supported", proven, True)
        if existing[0] not in ("exchange_join", "exchange_position", "exchange_condition"):
            return None
    rows, claim = normalized(local, text)
    features, points, explicit = assertion_router.observations(rows, refs, claim)
    extra, marks = support_alignment.measure(rows, refs, claim)
    f = features | {"x_" + k: v for k, v in extra.items()}
    if held:
        proof = None if explicit else potential(existing, local, refs, text, f)
        if proof and not features and text.rstrip().endswith(("?", "？")):
            return Review({}, [], "supported", proof, True)
        if not proof:
            return None
        return Review(f, points, "supported", proof)
    if not features or not points or not any(p["cited"] for p in points):
        return None
    channel = assertion_router.branch(f)
    if f.get("two_sources"):
        channel = "edge"
    elif extra.get("identity_cost", 0) > 0.38:
        channel = "owner"
        if marks and any(p["cited"] for p in marks):
            points = marks
    elif not channel and extra.get("outside", 0) > 0.28:
        channel = "gap"
    elif not channel and (extra.get("inferred") or extra.get("relation_gap")):
        channel = "edge"
    elif not channel and (extra.get("upgraded") or extra.get("assumed_action")):
        channel = "assumption"
    if not channel:
        return None
    return Review(f, points, channel)


# Name verified in the immutable study manifest. Never supplied by a meeting or caller.
MODES = ("adaptive", "prudent", "precise")
CHANNELS = ("voice", "outside", "role", "edge", "premise")
EXPLANATION = {
    "voice": "owner",
    "role": "owner",
    "outside": "gap",
    "edge": "edge",
    "premise": "assumption",
}


def route(f, primary):
    """Prefer local speaker evidence over global similarity.

    A role question attributed to the person asking it is a valid report.
    It is a candidate for escalation only with a separate discrepancy.
    """
    if f.get("x_lost_speaker", 0) >= 0.10 or f.get("x_unquoted_identity"):
        return "voice"
    if f.get("x_asking"):
        return None
    if (f.get("retold") or f.get("h_reported")) and not (
        f.get("x_outside", 0) >= 0.6 or f.get("h_deferred_action")
    ):
        return None
    if f.get("x_does_report") and not (
        f.get("x_outside", 0) >= 0.30
        or f.get("x_support_floor", 0) < 0.32
        or f.get("x_same_author")
        or f.get("x_unknown_label")
    ):
        return None
    if f.get("x_outside", 0) > 0.47 and f.get("x_weak_answer", 0) > 0.5:
        return "outside"
    if any(
        f.get(k) for k in ("x_cross_target", "x_inferred", "novel_purpose", "novel_origin")
    ) and (
        f.get("x_character_coverage", 0) < 0.75
        or any(f.get(k) for k in ("x_backward", "h_goal_in_question", "jump", "x_edge_switch"))
    ):
        return "edge"
    if primary == "owner" and (
        f.get("x_local_average", 0) < 0.56
        or f.get("x_support_floor", 0) < 0.35
        or f.get("x_outside", 0) > 0.28
    ):
        return "role"
    if primary == "assumption" and (
        any(f.get(k) for k in ("h_deferred_action", "x_assumed_action", "x_exclusive_terms"))
        or f.get("x_outside", 0) > 0.30
    ):
        return "premise"
    return None


def score(values):
    linear, forest = values
    return 0.75 * forest + 0.25 * linear


def evaluate(f):
    from meeting_agent.studio.support_weights import FOREST, LINEAR

    return score(assertion_router.evaluate(f, LINEAR, FOREST))


def review(local, refs, text, existing, *, mode, strict):
    from meeting_agent.studio import clause_policy
    from meeting_agent.studio.support_weights import CUTS

    if strict and existing and existing[1]["route"]["action"] == "withhold":
        return existing
    # Hard, directional contrasts never depend on a statistical score.
    if evidence := support_conflicts.contrast(local, refs, text):
        if existing and existing[1]["route"]["action"] == "withhold":
            return existing
        return "exchange_speaker", dict(
            route=dict(
                check="participant",
                mode="strict" if strict else "auto",
                action="withhold",
                detail="请对照标出的原话。改述中的发出方、接收方或负责对象可能对调了。",
            ),
            review_evidence=evidence,
        )
    check = assess(local, refs, text, existing)
    if not check:
        return existing
    if check.proof:
        if strict or (not check.hard and evaluate(check.fields) >= 0):
            return existing
        return clause_policy.warning(
            existing[0],
            "引用中可找到相应说法。请对照标出的原话，检查所述对象、条件与前后关系。",
            check.proof,
        )
    # Never let a statistical margin overrule independently matched
    # operands that have been joined by a new, unsupported relationship.
    if check.fields.get("two_sources"):
        family, action = "edge", "withhold"
    else:
        family = route(check.fields, check.channel)
        if not family:
            return existing
        margin = evaluate(check.fields) - CUTS[mode][family]
        if margin < -0.45 or (margin < 0 and existing):
            return existing
        action = "withhold" if margin >= 0 else "remind"
    issue, detail = assertion_router.DESCRIPTIONS[EXPLANATION[family]]
    return issue, dict(
        route=dict(
            check="participant" if family in ("role", "voice") else "joint",
            mode="strict" if strict else "auto",
            action=action,
            detail=detail,
        ),
        review_evidence=check.points,
    )
