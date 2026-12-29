"""Exercise real versioned QA services via a single recorded reply. No network or ML."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard, intelligence
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval import bullet_service as original
from scripts.public_eval import link_legacy
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

HOME = link_legacy.DATA / "clause-v1"
LOCK = PUBLIC / "clause-freeze.json"
GRADE = PUBLIC / "clause-readings.json"
PANELS = {"1.56.0": "old", "1.66.1": "previous", "1.67.0": "candidate", "1.68.0": "delivery"}
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "candidate": ("isolate", "rank_only", "evidence", "ranked", "new_strict"),
    "delivery": ("delivery",),
}
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "clause-probes.json"


def prepare_controls():
    from scripts.public_eval import clause_wire, witness_wire

    clause_wire.restore()
    pairs = []
    inputs = load(clause_wire.inputs.DATA)
    for kind, side, card in witness_wire.probes(inputs):
        pairs.append([kind, side, card["key"], card["refs"], card["claim"], card["turns"]])
    save(RAW, pairs)
    save(
        INDEX,
        {
            "pack": load(GRADE)["pack"],
            "order": sha(canonical(pairs)),
            "pairs": [[k, i] for k, i, *_ in pairs],
        },
    )


def target(name):
    return PUBLIC / f"clause-run-{name}.json"


def arm(key):
    if key not in ("isolate", "rank_only", "evidence"):
        return nullcontext()
    from meeting_agent.studio import clause_policy
    from scripts.public_eval.clause_regression import VARIANTS

    gate, keep = VARIANTS[key]
    return patch.multiple(clause_policy, GUARD=gate, RECOVER=keep)


def verify(side):
    fields = {
        "guard": sha(Path(claim_guard.__file__).read_bytes()),
        "service": sha(Path(intelligence.__file__).read_bytes()),
    }
    if side == "old":
        link_legacy.original()
    if side == "previous":
        require(
            fields
            == {
                "guard": "d7e1a0a4e2531d7316b900c2c38279590dfc0c2d6700292aeaad1f14736fc230",
                "service": "a2816ae4605e76407cb53d5ee6b126d1ec6708df09b80267386ef946981b9971",
            },
            "wrong original version",
        )
    if side == "candidate":
        from meeting_agent.studio import (
            answer_isolation,
            clause_policy,
            clause_trace,
            clause_weights,
            proposition,
        )

        require(clause_policy.GUARD == "ranked" and clause_policy.RECOVER, "altered switch")
        for m in (
            clause_policy,
            clause_trace,
            proposition,
            clause_weights,
            answer_isolation,
            claim_guard,
            intelligence,
        ):
            where = Path(m.__file__)
            require(
                load(LOCK)["files"]["src/meeting_agent/studio/" + where.name]
                == sha(where.read_bytes()),
                "wrong service code",
            )
    return fields


def one(row, n, mode):
    stub = Recorded(row)
    q = row["payload"]
    turns = [dict(id=i, speaker=s, text=v) for i, s, v in q["turns"]]
    doc = dict(
        meeting_id="probe",
        title="单次会议",
        source_revision="0" * 64,
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=turns,
    )
    req = intelligence.ToolRequest(
        tool="ask",
        question=q["question"],
        model="recorded",
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=False,
        strict_evidence=mode in ("strict", "new_strict"),
        balanced_evidence=mode == "balanced",
    )
    plan = intelligence.prepare(doc, req, stub, "probe", None)
    status = "ok"
    try:
        reply = intelligence.generate(stub, doc, req, plan, lambda _: None, None)
    except AgentError as exc:
        status = exc.code if exc.code in original.INVALID else "other"
        actions = [1] * n
    else:
        require(
            reply["requests"] == 1
            and reply["claim_checks"]["attempts"] == 0
            and not reply["claim_checks"]["failed"],
            "cost or error",
        )
        sent = intelligence._validated(
            json.loads(row["raw"])["items"], intelligence.Statement, {r["id"]: r for r in turns}, 8
        )
        require(len(sent) == n and (n or row["status"] == "empty"), "ungraded outcome")
        actions = original.actions(sent, reply)
        if partial := reply.get("partial_validation"):
            require(
                partial["original"] == n
                and 0 < partial["numeric"] <= actions.count(1)
                and 0 < partial["visible"] == n - actions.count(1) < n,
                "misreported recovery",
            )
            status = "partial"
    require(stub.calls == 1 and stub.prompt == original.PROMPT, "different instruction or retry")
    return [status, actions]


def probes(mode):
    panel = load(RAW)
    require(load(INDEX)["order"] == sha(canonical(panel)), "changed probes")
    results = []
    for _, _, _, refs, text, turns in panel:
        items = [dict(id="t" + str(i), speaker=s, text=v) for i, (s, v) in enumerate(turns, 1)]
        r = {"items": [{"text": text, "refs": ["t" + str(k) for k in refs]}]}
        claim_guard.check_result(
            "ask",
            r,
            items,
            strict_evidence=mode in ("strict", "new_strict"),
            balanced_evidence=mode == "balanced",
        )
        require(r["claim_checks"]["attempts"] == 0, "unexpected neural cost")
        results.append(int(bool(r.get("withheld"))))
    return results


def replay():
    side = PANELS[__version__]
    digests = verify(side)
    pack = load(HOME / "cross-pack.json")
    labels = load(GRADE)
    require(
        labels["freeze"] == sha(LOCK.read_bytes()) and sha(canonical(pack)) == labels["pack"],
        "do not alter first responses",
    )
    dest = target(side)
    trials = {}
    for mode in MODES[side]:
        with arm(mode):
            decisions = []
            timing = []
            for r, (state, ids) in zip(pack["rows"], labels["requests"], strict=True):
                require(state == r["status"], "different request")
                then = perf_counter_ns()
                decisions.append(one(r, len(ids), mode))
                timing.append((perf_counter_ns() - then) / 1e6)
            elapsed = {
                "p50": round(median(timing), 3),
                "p95": round(sorted(timing)[int(0.95 * len(timing))], 3),
            }
            if dest.exists():
                elapsed = load(dest)["results"][mode]["ms"]
            trials[mode] = {
                "actions": decisions,
                "ms": elapsed,
                "calls": len(timing),
                "additional": 0,
                "inferences": 0,
                "probes": probes(mode),
            }
            print(__version__, mode, len(decisions), "requests", flush=True)
    save(
        dest,
        dict(
            version=__version__,
            pack=labels["pack"],
            readings=sha(GRADE.read_bytes()),
            code=digests,
            results=trials,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--controls", action="store_true")
    if p.parse_args().controls:
        prepare_controls()
    else:
        replay()
