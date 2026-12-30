"""Allocate the same number of additional holds over the same prior decisions.

For each registered profile, use only cases that reached this specific
score. Baseline decisions and separate appeals are never redistributed.
"""

import json
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import premise_map
from meeting_agent.studio import premise_policy as policy
from scripts.public_eval import (
    briefings_gate as gate,
)
from scripts.public_eval import (
    briefings_service as service,
)
from scripts.public_eval import (
    briefings_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_queue import paired

OBS = PUBLIC / "briefings-ordering.json"


def capture(replies):
    service.check("candidate")
    packet = load(wire.PACK)
    receipt = load(service.target("candidate"))
    require(sha(canonical(packet)) == load(wire.GRADE)["pack"], "changed material")
    results = {}
    for mode in gate.ARMS:
        active = {}
        vectors = {}
        rank = policy.escalation
        compare = premise_map.compare

        def inspect(local, refs, text, *, compare=compare, vectors=vectors):
            profile = compare(local, refs, text)
            if profile:
                vectors[id(profile)] = (profile, (text.strip(), tuple(sorted(refs))))
            return profile

        def take(profile, delta, *, active=active, vectors=vectors, rank=rank, mode=mode):
            key = vectors[id(profile)][1]
            require(policy.GAPS[mode] == delta, "wrong threshold")
            if policy.activated(profile, "further"):
                row = [profile.issue, policy.score(profile), profile.values]
                require(active.setdefault(key, row) == row, "changed repeated input")
            return rank(profile, delta)

        ranks = []
        with (
            service.arm(mode),
            patch.object(premise_map, "compare", inspect),
            patch.object(policy, "escalation", take),
        ):
            for q, row, expected in zip(
                replies, packet["rows"], receipt["results"][mode]["actions"], strict=True
            ):
                if not q["statements"]:
                    continue
                active.clear()
                vectors.clear()
                require(
                    service.engine.one(row, len(q["statements"]), mode) == expected,
                    "altered decision",
                )
                for t in json.loads(row["raw"])["items"]:
                    ranks.append(active.get((t["text"].strip(), tuple(sorted(t["refs"])))))
        results[mode] = ranks
    return dict(study=sha(service.target("candidate").read_bytes()), ranks=results)


def verify(row, rank, mode):
    if rank is None:
        if mode == gate.ARMS[0]:
            require(
                all(row[key] == row["no_further"] for key in (mode, *service.SUPPORT)),
                "action without measured supplemental evidence",
            )
        return
    reason, margin, f = rank
    profile = premise_map.Profile(f, reason, ())
    require(
        reason in policy.EXPLAIN
        and all(type(z) is float and isfinite(z) and 0 < z <= 1 for z in f.values())
        and policy.activated(profile, "further")
        and margin == policy.score(profile)
        and f.get("site_" + reason) == 1.0
        and (row[mode] == "stop") == policy.decide(profile, "further", policy.GAPS[mode], margin),
        "incorrect ranking",
    )
    if mode == gate.ARMS[0]:
        require(
            row["no_further"] == "pass"
            and all((row[k] == "stop") == (margin >= cut) for k, cut in service.SUPPORT.items()),
            "different fixed and dynamic inputs",
        )


def study(replies):
    data = load(OBS)
    require(
        data["study"] == sha(service.target("candidate").read_bytes())
        and set(data["ranks"]) == set(gate.ARMS),
        "different study",
    )
    rows = [x for r in replies for x in r["statements"]]
    results = {}
    for mode, positions in data["ranks"].items():
        eligible = []
        for r, z in zip(rows, positions, strict=True):
            verify(r, z, mode)
            if z:
                eligible.append(r | dict(rank=z, previous="pass"))
        shared = [r for r in eligible if r["label"] in "AR" and r["label"] == r["other"]]
        results[mode] = dict(all=paired(eligible, mode), both=paired(shared, mode))
    return dict(ranking=sha(OBS.read_bytes()), modes=results)
