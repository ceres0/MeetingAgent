"""Reproduce equal-quota and threshold decisions using only the measured inputs.

Every direct conflict stays ahead of any discretionary comparison. The
remaining decisions are ranked by the *same* fitted score given to the
controller. The actual withdrawn count is shared only in retrospective analysis.
"""

import json
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import slot_router, slot_weights
from scripts.public_eval import roundtables_gate as gate
from scripts.public_eval import roundtables_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.roundtables_fit import fields, vote

OBS = PUBLIC / "roundtables-ordering.json"
CANDIDATES = (*gate.ARMS, *service.FIXED, "no_second", "no_probe")


def observe(local, refs, text, kind, assessment):
    from meeting_agent.studio import chain_review
    from scripts.public_eval import roundtables_observations

    info = roundtables_observations.measure(
        local, refs, text, kind, assessment, chain_review.rank, chain_review.NOTICE_GAP
    )
    if not info:
        return None
    context, f = info
    if slot_router.direct(context[-1], fields(f, "w_")):
        return "mandatory"
    if context[1] < slot_router.MINIMUM:
        return None
    margin = slot_router.estimate(f, slot_weights.FULL)
    return [context[0], margin, context, f]


def capture(replies):
    from meeting_agent.studio import slot_router
    from scripts.public_eval import roundtables_wire as wire

    service.check("candidate")
    original = load(wire.PACK)
    require(sha(canonical(original)) == load(wire.GRADE)["pack"], "unmatched replies")
    ranks = []
    dispatch = slot_router.review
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
        with patch.object(slot_router, "review", tap):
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
    if row["previous"] == "stop":
        require(rank is None, "a recovery was billed as a new withdrawal")
        return
    if rank == "mandatory":
        require(all(row[k] == "stop" for k in CANDIDATES), "lost a direct contrast")
        return
    require(row["recover_only"] != "stop", "dropped mandatory finding")
    if rank is None:
        require(all(row[k] != "stop" for k in CANDIDATES), "unmeasured intervention")
        return
    kind, margin, context, f = rank
    family, score, base, cut, focus, signal, channel = context
    require(
        kind == family
        and base in (1.0, 1.25, 1.75, 2.5)
        and round(base - cut, 6) in (0.0, 0.35, 0.5)
        and type(score) is float
        and isfinite(score)
        and score >= slot_router.MINIMUM
        and margin == slot_router.estimate(f, slot_weights.FULL)
        and all(type(v) is float and 0 <= v <= 1 for v in f.values())
        and f["which"] == float(score >= cut)
        and f["kind_" + kind] == f["focus_" + focus] == f["view_" + channel] == 1.0
        and not slot_router.direct(channel, fields(f, "w_")),
        "misaligned observations",
    )
    other = slot_router.estimate(slot_router.structure(f), slot_weights.STRUCTURE)
    for key in CANDIDATES:
        if key in service.FIXED:
            withdrawn = margin >= service.FIXED[key]
        else:
            details = list(context)
            measured = margin
            if key == "no_probe":
                details[3] = base
                measured = slot_router.estimate(
                    f | dict(which=float(score >= base)), slot_weights.FULL
                )
            withdrawn = vote(
                details,
                f,
                measured,
                None if key == "no_second" else other,
                slot_router.PROFILE.get(key, 0.0),
            )
        require((row[key] == "stop") == withdrawn, "different action " + key)
