"""Give an offline fixed ordering exactly as many restorations as the adaptive policy.

The oracle quota is for retrospective comparison only. A live application does
not know which disclosures the rest of the study will allow.
"""

import json
from collections import Counter, defaultdict
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import dispute_review as policy
from scripts.public_eval import (
    operators_features,
)
from scripts.public_eval import (
    operators_gate as gate,
)
from scripts.public_eval import (
    operators_service as service,
)
from scripts.public_eval import (
    operators_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

OBS = PUBLIC / "operators-ordering.json"


def capture(replies):
    service.check("candidate")
    packet = load(wire.PACK)
    receipt = load(service.target("candidate"))
    require(sha(canonical(packet)) == load(wire.GRADE)["pack"], "changed material")
    results = {}
    original = policy.permit
    pick = policy.choose

    def replay(mode):
        active = {}

        def observe(local, refs, text, issue, form, current):
            key = text.strip(), tuple(sorted(refs))

            def choose(item, level):
                require(mode == current and level == policy.LEVELS[mode], "wrong threshold")
                entry = [item.form, policy.margin(item.evidence), item.evidence]
                require(active.setdefault(key, entry) == entry, "changed evidence on duplicate")
                return pick(item, level)

            with patch.object(policy, "choose", choose):
                return original(local, refs, text, issue, form, current)

        rows = []
        with service.arm(mode), patch.object(policy, "permit", observe):
            for q, row, expected in zip(
                replies, packet["rows"], receipt["results"][mode]["actions"], strict=True
            ):
                if not q["statements"]:
                    continue
                active.clear()
                require(
                    service.engine.one(row, len(q["statements"]), mode) == expected,
                    "changed during capture",
                )
                for t in json.loads(row["raw"])["items"]:
                    rows.append(active.get((t["text"].strip(), tuple(sorted(t["refs"])))))
        return rows

    for mode in gate.ARMS:
        results[mode] = replay(mode)
    return dict(study=sha(service.target("candidate").read_bytes()), ranks=results)


def verify(row, rank, mode):
    if rank is None:
        if mode == gate.ARMS[0]:
            require(
                all(
                    row[key] == row["keep_stops"]
                    for key in (mode, *service.REOPEN, "no_context_gate")
                ),
                "unrecorded decision",
            )
        return
    reason, score, v = rank
    item = policy.Review(reason, v, ())
    require(
        reason in operators_features.CODES
        and v
        and "match_length" in v
        and all(type(z) is float and isfinite(z) and 0 < z <= 1 for z in v.values())
        and score == policy.margin(v)
        and (row[mode] == "pass") == policy.decision(item, policy.LEVELS[mode], score)
        and (row[mode] == "stop" or row[mode + "_notice"]),
        "incorrect restoration",
    )
    if mode == gate.ARMS[0]:
        require(
            row["keep_stops"] == "stop"
            and all(
                (row[k] == "pass") == (score <= cut)
                for k, cut in (service.REOPEN | {"no_context_gate": 1.5}).items()
            ),
            "different fixed inputs",
        )


def matched(entries, mode):
    groups = defaultdict(list)
    for i, (row, score) in enumerate(entries):
        groups[row["source"], row["question"], row["model"]].append((i, row, score))

    def vector(rows):
        return {k: sum(r["label"] == k for _, r, _ in rows) for k in "ARU"}

    released = []
    fixed = []
    parts = []
    for key, rows in sorted(groups.items()):
        live = [r for r in rows if r[1][mode] == "pass"]
        base = sorted(rows, key=lambda r: (r[2], r[0]))[: len(live)]
        released.extend(live)
        fixed.extend(base)
        parts.append(
            dict(stratum=list(key), available=len(rows), fixed=vector(base), routed=vector(live))
        )
    changes = Counter()
    for sign, rows in ((1, released), (-1, fixed)):
        for _, row, _ in rows:
            if row["label"] in "AR":
                changes[row["cluster"]] += sign * (1 if row["label"] == "A" else -1)
    common = len({v[0] for v in released} & {v[0] for v in fixed})
    return dict(
        size=len(entries),
        quota=len(fixed),
        common=common,
        routed=vector(released),
        fixed=vector(fixed),
        by_stratum=parts,
        better=sum(z > 0 for z in changes.values()),
        worse=sum(z < 0 for z in changes.values()),
    )


def study(replies):
    data = load(OBS)
    require(
        data["study"] == sha(service.target("candidate").read_bytes())
        and set(data["ranks"]) == set(gate.ARMS),
        "different scoring record",
    )
    counts = load(service.routing("candidate"))["counts"]
    rows = [r for q in replies for r in q["statements"]]
    result = {}
    for mode, ranks in data["ranks"].items():
        active = []
        for row, rank in zip(rows, ranks, strict=True):
            verify(row, rank, mode)
            if rank:
                active.append((row, rank[1]))
        full = matched(active, mode)
        require(
            len(active) == counts[mode].get("eligible", 0)
            and full["quota"] == counts[mode].get("reopened", 0),
            "unaccounted permission",
        )
        both = [
            (row, score)
            for row, score in active
            if row["label"] in "AR" and row["label"] == row["other"]
        ]
        result[mode] = dict(all=full, both=matched(both, mode))
    return dict(ranking=sha(OBS.read_bytes()), modes=result)
