"""Score-only control with the same quota in each question, source and generator stratum."""

import json

from scripts.public_eval import summit_gate as gate
from scripts.public_eval import summit_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

OBS = PUBLIC / "summit-ordering.json"
OUT = PUBLIC / "summit-ranking.json"
CANDIDATES = (*gate.ARMS, "uniform", "uniform_high", "flat", "recover_only", "no_probe")


def capture(replies):
    from meeting_agent.studio import chain_review, exchange_check, ownership_review, probe_policy
    from meeting_agent.studio import predicate_review as decision
    from scripts.public_eval import summit_wire as wire

    service.check("candidate")
    original = load(wire.PACK)
    require(sha(canonical(original)) == load(wire.GRADE)["pack"], "unmatched replies")
    ranks = []
    for q, input_ in zip(replies, original["rows"], strict=True):
        if not q["statements"]:
            continue
        turns = [dict(id=k, speaker=name, text=s) for k, name, s in input_["payload"]["turns"]]
        locations = {x["id"]: i for i, x in enumerate(turns)}
        for row, item in zip(q["statements"], json.loads(input_["raw"])["items"], strict=True):
            if row["previous"] == "stop":
                ranks.append(None)
                continue
            if row["recover_only"] == "stop":
                ranks.append("mandatory")
                continue
            refs = item["refs"]
            data = decision.extract(
                exchange_check.nearby(turns, locations, refs), refs, item["text"]
            )
            if not data or not (kind := decision.route(data.values, data.topic)):
                ranks.append(None)
                continue
            value = chain_review.rank(
                exchange_check.nearby(turns, locations, refs), refs, item["text"], data, -1e6
            )
            cut = ownership_review.cut(
                probe_policy.PROFILE[gate.ARMS[0]], kind, item["text"], refs, data.values
            )
            nudge = (
                probe_policy.read(exchange_check.nearby(turns, locations, refs), refs, item["text"])
                if probe_policy.applicable(kind)
                else None
            )
            shift = round(nudge[0] * 1000) if nudge else 0
            ranks.append(
                [kind, round(value * 1_000_000), round(cut * 1000), shift]
                if value is not None
                else None
            )
    return dict(study=sha(service.target("candidate").read_bytes()), ranks=ranks)


def check(row, rank):
    from meeting_agent.studio import chain_weights, ownership_review, probe_policy

    if row["previous"] == "stop":
        require(rank is None, "recovery cannot enter allocation")
        return
    if rank == "mandatory":
        require(all(row[k] == "stop" for k in CANDIDATES), "unshared mandatory decision")
        return
    require(row["recover_only"] != "stop", "fixed evidence treated as discretionary")
    if rank is None:
        require(all(row[k] != "stop" for k in CANDIDATES), "unranked extra withdrawal")
        return
    route, v, base, change = rank
    require(
        type(v) is int
        and abs(v) <= 100_000_000
        and route in chain_weights.CUTS["linked"]
        and base in (850, 1000, 1250, 2500)
        and change in (0, 350, 500)
        and (not change or probe_policy.applicable(route)),
        "malformed score",
    )
    for m in (*gate.ARMS, "uniform", "uniform_high", "flat", "no_probe"):
        if m == "no_probe":
            t = base / 1000
        elif m in gate.ARMS:
            raw = base / 1000 + (
                0 if base == 2500 else ownership_review.PROFILE[probe_policy.PROFILE[m]]
            )
            t = max(probe_policy.LOWEST, raw - change / 1000)
        else:
            t = service.THRESHOLDS[m]
        require(
            v >= t * 1_000_000 - 1 if row[m] == "stop" else v <= t * 1_000_000 + 1,
            "score contradicts action",
        )
