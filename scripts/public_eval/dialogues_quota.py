"""Control the extra withdrawals per party count, question and answer model.

Only statements that actually reached the live ranker enter its pool. The
anonymous ledger rederives each decision from the measured ranks and span
constraints. No original passages, answers or identifiers are written.
"""

import json
import math
from unittest.mock import patch

from scripts.public_eval import dialogues_gate as gate
from scripts.public_eval import dialogues_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

OBS = PUBLIC / "dialogues-ordering.json"
CANDIDATES = (*gate.ARMS, *service.THRESHOLDS, "fixed_both", "base_only", "no_probe")
FIELDS = (
    "power",
    "max_topic_debt",
    "max_ask",
    "max_speaker",
    "max_orphan",
    "ongoing",
    "plural",
    "quoted",
    "collective",
    "assigned",
    "named",
)


def observe(local, refs, text, kind, assessment):
    from meeting_agent.studio import chain_review, context_route, probe_policy, topic_router

    raw = chain_review.rank(local, refs, text, assessment, -1e6)
    if raw is None:
        return None
    base = context_route.cut("targeted", kind, text, refs, assessment.values)
    nudge = probe_policy.read(local, refs, text) if probe_policy.applicable(kind) else None
    shift = nudge[0] if nudge else 0.0
    report = topic_router.inspect(local, refs, text)
    if report:
        match, signal = report
        focus = match.focus
        values = [match.values.get(v, 0.0) for v in FIELDS]
    else:
        focus = signal = values = None
    return [kind, service.joint_rank(raw, focus, signal), raw, base, shift, focus, signal, values]


def capture(replies):
    from meeting_agent.studio import topic_router
    from scripts.public_eval import dialogues_wire as wire

    service.check("candidate")
    original = load(wire.PACK)
    require(sha(canonical(original)) == load(wire.GRADE)["pack"], "unmatched replies")
    ranks = []
    dispatch = topic_router.review
    seen = {}

    def tap(local, refs, text, existing, **kwargs):
        key = text.strip(), tuple(sorted(refs))
        record = observe(local, refs, text, kwargs["kind"], kwargs["assessment"])
        require(seen.setdefault(key, record) == record, "ambiguous rank")
        return dispatch(local, refs, text, existing, **kwargs)

    arm = gate.ARMS[0]
    actions = load(service.target("candidate"))["results"][arm]["actions"]
    for q, row, receipt in zip(replies, original["rows"], actions, strict=True):
        statements = q["statements"]
        if not statements:
            continue
        seen.clear()
        with patch.object(topic_router, "review", tap):
            require(service.engine.one(row, len(statements), arm) == receipt, "changed service")
        for case, item in zip(statements, json.loads(row["raw"])["items"], strict=True):
            key = item["text"].strip(), tuple(sorted(item["refs"]))
            if case["previous"] == "stop":
                ranks.append(None)
            elif case["recover_only"] == "stop":
                ranks.append("mandatory")
            else:
                ranks.append(seen.get(key))
    return dict(study=sha(service.target("candidate").read_bytes()), ranks=ranks)


def check(row, rank):
    from meeting_agent.studio import predicate_review, probe_policy, topic_router

    if row["previous"] == "stop":
        require(rank is None, "recovery cannot enter allocation")
        return
    if rank == "mandatory":
        require(all(row[k] == "stop" for k in CANDIDATES), "unshared mandatory decision")
        return
    require(row["recover_only"] != "stop", "lost mandatory decision")
    if rank is None:
        require(all(row[k] != "stop" for k in CANDIDATES), "unranked withdrawal")
        return
    kind, joint, raw, base, shift, focus, signal, values = rank
    require(
        kind in predicate_review.FAMILIES
        and type(raw) is float
        and math.isfinite(raw)
        and base in (1.0, 1.25, 1.75, 2.5)
        and shift in (0.0, 0.35, 0.5)
        and (not shift or probe_policy.applicable(kind)),
        "invalid prior score",
    )
    if focus is None:
        require(signal is values is None, "missing comparison")
        f = {}
    else:
        require(
            focus in (*topic_router.DETAILS, "item")
            and type(signal) is float
            and math.isfinite(signal)
            and len(values) == len(FIELDS)
            and all(type(x) is float and 0 <= x <= 1 for x in values),
            "bad local measure",
        )
        f = dict(zip(FIELDS, values, strict=True))
    require(joint == service.joint_rank(raw, focus, signal), "ranking changed")
    for m in CANDIDATES:
        if m in service.THRESHOLDS:
            veto = raw >= service.THRESHOLDS[m]
        elif m == "fixed_both":
            veto = joint >= 1.25
        else:
            cut = max(0.5, base - (0 if m == "no_probe" else shift))
            extra = (
                m != "base_only"
                and focus
                and topic_router.decide(
                    kind, raw, focus, f, signal, topic_router.PROFILE.get(m, 0.0)
                )
            )
            veto = raw >= cut or bool(extra)
        require((row[m] == "stop") == veto, "score contradicts action " + m)
