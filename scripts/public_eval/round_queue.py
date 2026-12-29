"""Score-only control with the same quota in each question, source and generator stratum."""

import argparse
import json
from collections import Counter, defaultdict

from scripts.public_eval import round_gate as gate
from scripts.public_eval import round_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OBS = PUBLIC / "round-ordering.json"
OUT = PUBLIC / "round-ranking.json"
CANDIDATES = (*gate.ARMS, "uniform", "uniform_high", "recover_only")


def capture(replies):
    from meeting_agent.studio import claim_resolution, claim_sequence, exchange_check
    from meeting_agent.studio import predicate_review as decision
    from scripts.public_eval import round_wire as wire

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
            bag = claim_sequence.compare(
                exchange_check.nearby(turns, locations, refs), refs, item["text"]
            )
            if not bag:
                ranks.append(None)
                continue
            ranks.append(
                [
                    kind,
                    round(
                        claim_resolution.score(data.values | claim_resolution.pool(bag)) * 1_000_000
                    ),
                ]
            )
    return dict(study=sha(service.target("candidate").read_bytes()), ranks=ranks)


def check(row, rank):
    from meeting_agent.studio.resolution_weights import CUTS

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
    route, v = rank
    require(
        type(v) is int and abs(v) <= 100_000_000 and route in CUTS[gate.ARMS[0]], "malformed score"
    )
    for m in (*gate.ARMS, "uniform", "uniform_high"):
        t = CUTS[m][route] if m in gate.ARMS else 2.0 if m == "uniform" else 2.5
        require(
            v >= t * 1_000_000 - 1 if row[m] == "stop" else v <= t * 1_000_000 + 1,
            "score contradicts action",
        )


def paired(rows, mode):
    common = defaultdict(list)
    for i, row in enumerate(rows):
        if row["rank"] is not None:
            common[tuple(row[k] for k in ("source", "question", "model"))].append((i, row))

    def priority(t):
        i, row = t
        v = row["rank"]
        return (0, 0, i) if v == "mandatory" else (1, -v[1], i)

    def vector(items):
        return {k: sum(r["label"] == k for _, r in items) for k in "ARU"}

    fixed = []
    live = []
    groups = []
    for key, part in sorted(common.items()):
        added = [(i, r) for i, r in part if r[mode] == "stop"]
        first = sorted(part, key=priority)[: len(added)]
        require(
            all(r["rank"] != "mandatory" for _, r in sorted(part, key=priority)[len(added) :]),
            "lost a hard stop",
        )
        groups.append(
            dict(stratum=list(key), available=len(part), fixed=vector(first), routed=vector(added))
        )
        live += added
        fixed += first
    changes = Counter()
    for sign, values in ((1, live), (-1, fixed)):
        for _, r in values:
            if r["label"] != "U":
                changes[r["cluster"]] += sign * (1 if r["label"] == "R" else -1)
    a, b = {i for i, _ in fixed}, {i for i, _ in live}
    require(
        len(a) == len(b) == sum(r["previous"] != "stop" and r[mode] == "stop" for r in rows),
        "unmatched quota",
    )
    return dict(
        size=len(rows),
        eligible=sum(map(len, common.values())),
        quota=len(a),
        common=len(a & b),
        overlap_mandatory=sum(r["rank"] == "mandatory" for _, r in live),
        fixed=vector(fixed),
        routed=vector(live),
        by_stratum=groups,
        better=sum(v > 0 for v in changes.values()),
        worse=sum(v < 0 for v in changes.values()),
    )


def study(replies):
    data = load(OBS)
    require(
        data["study"] == sha(service.target("candidate").read_bytes()), "different evidence run"
    )
    entries = []
    for r, x in zip([r for q in replies for r in q["statements"]], data["ranks"], strict=True):
        check(r, x)
        entries.append(r | dict(rank=x))
    same = [r for r in entries if r["label"] in "AR" and r["label"] == r["other"]]
    return dict(
        ranking=sha(OBS.read_bytes()),
        modes={k: dict(all=paired(entries, k), both=paired(same, k)) for k in gate.ARMS},
    )


if __name__ == "__main__":
    from scripts.public_eval import round_ledger

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    replies = round_ledger.load_results()[0]
    if args.capture:
        save(OBS, capture(replies))
    result = study(replies)
    if args.capture:
        save(OUT, result)
    require(load(OUT) == result, "ordering changed")
    for m, rows in result["modes"].items():
        part = rows["all"]
        print(m, part["quota"], part["fixed"], part["routed"])
