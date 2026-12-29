"""Verify a statement against its own evidence before escalating or recovering it.

Routing is local and disjoint. A model score cannot overturn an independent
contradiction. A recovered sentence keeps a notice and the original citations.
"""

import re

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    assertion_router,
    claim_edits,
    claim_limits,
    claim_sequence,
    meaning,
    predicate_pairs,
    proposition,
    support_conflicts,
    support_policy,
)
from meeting_agent.studio import (
    clause_trace as cues,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio import (
    predicate_review as prior,
)

MODES = ("responsive", "cautious", "restricted")
REPORT = re.compile("表示|提出|提及|提到|说明|指出|认为|强调|建议|主张")
PROTECTED = re.compile(
    r"更正|纠正|取消|承诺|通过了|签署|审批|审核|批复|批准|审议|交付|完成|同意|"
    r"负责(?!说明|介绍|询问)|承办|必须|委托|申请|许可|尚需|不得|拨付|支付|否则|方可"
)
BARRIER = re.compile("只有|除非|如有|需要先|待.{1,48}后|仅在|须|如需|之后才|一旦|前提")


def pool(matrix):
    # No per-document vocabulary. Retain both a local extreme and the
    # fraction of clauses that support that observation.
    keys = {k for v in matrix for k in v}
    result = {}
    for k in sorted(keys):
        values = [u.get(k, 0.0) for u in matrix]
        result["top_" + k] = max(values)
        result["mean_" + k] = round(sum(values) / len(values), 5)
    return result


def score(f, *, retain=False):
    from meeting_agent.studio import resolution_weights as model

    linear, tree = assertion_router.evaluate(f, *(model.RETAIN if retain else model.CHECK))
    return 0.25 * linear + 0.75 * tree


def erase(source):
    """A prefix condition binds its whole sentence. For a consequence
    following a necessary condition, mask the licensed action itself.
    The projected evidence is used only to test stability, never as a citation.
    """
    retained = []
    for line in claim_sequence.SPLIT.findall(source):
        cue = meaning._COND.search(line)
        if not cue:
            retained.append(line)
        elif cue[0] in ("才能", "才可以"):
            retained.extend(v for v in line.split(",") if not meaning._COND.search(v))
        elif "," in line[: cue.start()]:
            retained.append(line[: cue.start()].rsplit(",", 1)[0])
    return "。".join(retained)


def stable_report(local, refs, text, values):
    if len(refs) > 4 or len(text) > 210 or values.get("x_outside", 0) > 0.12:
        return False
    if values.get("x_local_average", 0) < 0.55 or values.get("x_support_floor", 0) < 0.34:
        return False
    if any(
        values.get(k)
        for k in (
            "x_unknown_label",
            "x_unquoted_identity",
            "x_lost_speaker",
            "two_sources",
            "misplaced",
            "x_assumed_action",
            "x_inferred",
        )
    ):
        return False
    rows, statement = support_policy.normalized(local, text)
    raw = roles.norm(statement)
    if (
        not REPORT.search(raw)
        or PROTECTED.search(raw)
        or roles.DECIDE.search(raw)
        or cues.TITLE.search(raw)
    ):
        return False
    rows = [r for r in rows if r["id"] in refs and not proposition.is_question(r)]
    if not rows:
        return False
    source = "。".join(roles.norm(r["text"]) for r in rows)
    if PROTECTED.search(source) or BARRIER.search(source) or not meaning._COND.search(source):
        return False
    retained = erase(source)
    if not retained:
        return False
    original = set(paths.grams(raw)) & set(paths.grams(source))
    missing = original - set(paths.grams(retained))
    if len(original) < 5 or len(missing) > 0.12 * len(original):
        return False
    figures = set(claim_sequence.COUNT.findall(raw))
    if not figures <= set(claim_sequence.COUNT.findall(retained)):
        return False
    # Any unpreserved completion, approval or assigned task blocks the
    # exception even if the rest of a long paragraph matches perfectly.
    if (meaning._DONE.search(raw) or meaning._FINAL.search(raw)) and any(
        v not in retained for pat in (meaning._DONE, meaning._FINAL) for v in pat.findall(raw)
    ):
        return False
    return True


def confirm(local, refs, text, issue):
    result = prior.extract(local, refs, text)
    if not result or not stable_report(local, refs, text, result.values):
        return None
    bag = claim_sequence.compare(local, refs, text)
    if not bag:
        return None
    f = result.values | pool(bag) | {"flag_" + issue: 1.0}
    if score(f, retain=True) >= -0.5:
        return None
    return issue, dict(
        route=dict(
            mode="auto",
            action="remind",
            check="exchange",
            detail="这句复述的观点在移除受条件约束的部分后仍有依据。请核对是否另有执行前提。",
        ),
        review_evidence=result.points,
    )


# Syntactic variations with an identical negative reading. A variation
# can trigger a check but never supplies evidence which is not already cited.
NEGATIVE = (
    re.compile("没办法|没有办法|无法|没法"),
    re.compile("尚未|仍未|还没有|还未"),
    re.compile("无需|不需要|不必"),
)


def equivalent_negative(local, refs, text):
    from meeting_agent.studio.claim_guard import ClaimGuard

    if len(refs) != 1 or len(text) > 210 or PROTECTED.search(text) or BARRIER.search(text):
        return None
    turn = next(r for r in local if r["id"] == refs[0])
    source = turn["text"]
    if BARRIER.search(source) or proposition.is_question(turn):
        return None
    for pattern in NEGATIVE:
        matches = list(pattern.finditer(text))
        anchors = list(pattern.finditer(source))
        if len(matches) != 1 or len(anchors) != 1:
            continue
        a, b = matches[0], anchors[0]
        context = next(
            (
                v[0]
                for v in proposition.SEGMENT.finditer(source)
                if v.start() <= b.start() < v.end()
            ),
            "",
        )
        if not context or PROTECTED.search(context) or a[0] == b[0]:
            continue
        prefix = text[max(0, a.start() - 2) : a.start()]
        suffix = re.split("[，,。；;！!？?]", text[a.end() :], maxsplit=1)[0]
        tail = re.split("[，,。；;！!？?]", source[b.end() :], maxsplit=1)[0]
        if (
            len(prefix) < 2
            or len(suffix) < 4
            or source[max(0, b.start() - 2) : b.start()] != prefix
            or tail[:2] != suffix[:2]
            or not any(suffix[i : i + 4] in tail[:18] for i in range(min(10, len(suffix) - 3)))
            or meaning._NEG.search(tail)
            or meaning._NEG.search(suffix)
        ):
            continue
        if any(
            s[max(0, m.start() - 1) : m.start()] in ("不", "未", "无", "没")
            for s, m in ((text, a), (source, b))
        ):
            continue
        # Substitute only in a discarded copy, on the *claim* side. Another
        # standalone concern is a veto, including the older single-source route.
        normalized = text[: a.start()] + b[0] + text[a.end() :]
        guard = ClaimGuard()
        if guard.review(normalized, [source], draft_answer=True) or guard.advice:
            continue
        result = prior.extract(local, refs, text)
        rows = claim_sequence.compare(local, refs, text)
        if not result or not rows or result.values.get("x_outside", 0.0) > 0.08:
            continue
        if any(
            result.values.get(k)
            for k in (
                "x_lost_speaker",
                "x_unquoted_identity",
                "x_unknown_label",
                "misplaced",
                "x_inferred",
                "two_sources",
            )
        ):
            continue
        if score(result.values | pool(rows) | {"flag_polarity": 1.0}, retain=True) >= 0:
            continue
        return "polarity", dict(
            route=dict(
                mode="auto",
                action="remind",
                check="exchange",
                detail="对应动作和前后的否定表达可以对上。请核对说话人，以及否定范围是否与原话一致。",
            ),
            review_evidence=[
                dict(
                    ref=turn["id"],
                    kind="anchor",
                    cited=True,
                    start=b.start() - 2,
                    end=b.end() + min(len(tail), 48),
                )
            ],
        )
    return None


def revisit(local, refs, statement, risk, secondary):
    """An early condition or modality warning may have come from a different action."""
    if (
        not prior.bounded(local, refs, statement)
        or claim_limits.dispute(local, refs, statement)
        or claim_limits.moved_period(local, refs, statement)
    ):
        return None
    if claim_edits.contrast(local, refs, statement):
        return None
    if risk == "modality":
        return prior.modality(local, refs, statement, secondary)
    if risk == "polarity" and not secondary:
        if support_conflicts.contrast(local, refs, statement) or predicate_pairs.contrast(
            local, refs, statement
        ):
            return None
        return equivalent_negative(local, refs, statement)
    if risk != "condition" or (secondary and secondary[1]["route"]["action"] == "withhold"):
        return None
    if support_conflicts.contrast(local, refs, statement) or predicate_pairs.contrast(
        local, refs, statement
    ):
        return None
    return confirm(local, refs, statement, risk)


def direct(local, refs, text, strict):
    if conflict := support_conflicts.contrast(local, refs, text):
        return prior.locating("role", conflict, strict, "withhold")
    if issue := claim_limits.dispute(local, refs, text):
        kind, mark = issue
        detail = (
            "原话中的数值是预期，改述可能把它当成已发生的事实。"
            if kind == "forecast"
            else "原话给出的是数值边界，改述未保留相应限定。请核对实际范围。"
        )
        return ("modality" if kind == "forecast" else "route_direction"), dict(
            route=dict(
                mode="strict" if strict else "auto", action="withhold", check="joint", detail=detail
            ),
            review_evidence=[mark],
        )
    finding = claim_edits.contrast(local, refs, text)
    if finding and finding[0] != "possible":
        return edited(finding, strict)
    if change := predicate_pairs.contrast(local, refs, text):
        return prior.marked_pair(change, strict)
    return edited(finding, strict) if finding else None


def edited(finding, strict):
    key, marks = finding
    issue, detail = {
        "condition": (
            "exchange_condition",
            "原话里的行动有生效条件。请确认删去前提后，这句话还能否成立。",
        ),
        "owner": ("exchange_speaker", "原话中的自述被转到了另一人名下，请核对发言人和被描述的人。"),
        "causal": ("exchange_join", "原话分别提到这两件事，改述把其中一项写成了另一项的原因。"),
        "possible": (
            "exchange_join",
            "两处内容能分别找到依据。请核对说话人是否也说明了二者之间的联系。",
        ),
    }[key]
    action = "remind" if key == "possible" and not strict else "withhold"
    return issue, dict(
        route=dict(
            mode="strict" if strict else "auto",
            action=action,
            check="participant" if key == "owner" else "joint",
            detail=detail,
        ),
        review_evidence=marks,
    )


def review(local, refs, text, existing, *, mode, strict, permit_release=True):
    from meeting_agent.studio.resolution_weights import CUTS

    if not prior.bounded(local, refs, text):
        return existing
    held = existing and existing[1]["route"]["action"] == "withhold"
    if held and (strict or not permit_release):
        return existing
    hint = direct(local, refs, text, strict)
    if held:
        if hint or claim_limits.moved_period(local, refs, text):
            return existing
        previous = prior.review(local, refs, text, existing, mode="contextual", strict=False)
        if previous and previous[1]["route"]["action"] == "remind":
            return previous
        if existing[0] == "exchange_condition":
            return confirm(local, refs, text, existing[0]) or existing
        return existing
    if hint and hint[1]["route"]["action"] == "withhold":
        return hint
    existing = existing or hint
    result = prior.extract(local, refs, text)
    if not result:
        return existing
    if result.values.get("two_sources"):
        return prior.locating("edge", result.points, strict, "withhold")
    kind = prior.route(result.values, result.topic)
    if not kind:
        return existing
    matrix = claim_sequence.compare(local, refs, text)
    if not matrix:
        return existing
    level = score(result.values | pool(matrix)) - CUTS[mode][kind]
    if level >= 0:
        return prior.locating(kind, result.points, strict, "withhold")
    if level >= -0.5 and not existing:
        return prior.locating(kind, result.points, strict, "remind")
    return existing
