"""Replay the entire original response against one unmodified service tree.

Only the registered conservative control changes the candidate switch in
memory, in this offline process. No product request can select that switch.
"""

import argparse
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import bullet_service as service
from scripts.public_eval import link_legacy as old
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import run
from scripts.public_eval.semantic_runner import save

HOME = old.DATA / "witness-v1"
GRADE = PUBLIC / "witness-readings.json"
LOCK = PUBLIC / "witness-freeze.json"
VERSIONS = {"1.56.0": "base", "1.64.0": "current", "1.65.0": "candidate", "1.66.0": "release"}


def path(label, study="actions"):
    return PUBLIC / f"witness-{study}-{label}.json"


def provenance(stage):
    guard = sha(Path(claim_guard.__file__).read_bytes())
    if stage == "base":
        old.original()
    elif stage == "current":
        require(
            guard == "4f7358ae0fda9fb22cce0c9da0c904afee684365bd914969b30c7f1e9ebf3c9b",
            "not the deployed baseline",
        )
    elif stage == "candidate":
        require(
            load(LOCK)["files"]["src/meeting_agent/studio/claim_guard.py"] == guard
            and claim_guard.RECHECK_SUPPORT
            and claim_guard.REQUIRE_WITNESS,
            "unregistered paired comparison",
        )
    return guard


def apply(pack, requests, mode="daily"):
    times = []
    decision = []
    for item, (_, pairs) in zip(pack["rows"], requests, strict=True):
        start = perf_counter_ns()
        decision.append(service.one(item, len(pairs), mode=mode))
        times.append((perf_counter_ns() - start) / 1e6)
    return decision, dict(
        count=len(times),
        p50=round(median(times), 3),
        p95=round(sorted(times)[int(0.95 * len(times))], 3),
        total=round(sum(times), 3),
    )


def history(stage):
    groups = {}
    for tag, location in (
        ("first", "exchange-v1/test-pack.json"),
        ("second", "cross-v1/cross-pack.json"),
        ("third", "owner-v1/cross-pack.json"),
    ):
        units = [
            r
            for r in load(old.DATA / location)["rows"]
            if tag != "first" or r["id"].endswith("-prior")
        ]
        values = [old.encode(run(r)) if r["status"] == "ok" else 1 for r in units]
        groups[tag] = {"inputs": sha(canonical(units)), "actions": values}
    pack = load(old.HOME / "cross-pack.json")
    require(sha(canonical(pack)) == load(old.GRADE)["pack"], "different fourth panel")
    reqs = [(None, q) for q in load(PUBLIC / "bullet-readings.json")["requests"]]
    groups["fourth"] = {"inputs": sha(canonical(pack)), "actions": apply(pack, reqs)[0]}
    save(path(stage, "history"), groups)
    print(stage, "prior requests", sum(len(r["actions"]) for r in groups.values()))


def controls():
    from scripts.public_eval.witness_wire import DATA, confirm, probes

    confirm()
    items = [[k, n, x["refs"], x["claim"], x["turns"]] for k, n, x in probes(load(DATA))]
    save(HOME / "witness-controls.json", items)
    print("controlled statements", len(items))


def probe():
    rows = load(HOME / "witness-controls.json")
    answer = []
    for name, side, refs, claim, source in rows:
        turns = [{"id": f"t{i}", "text": t, "speaker": s} for i, (s, t) in enumerate(source, 1)]
        result = {"items": [{"text": claim, "refs": [f"t{j}" for j in refs]}]}
        claim_guard.check_result("ask", result, turns)
        require(not result["claim_checks"]["attempts"], "unexpected model")
        answer.append([name, side, int(bool(result.get("withheld")))])
    return {"input": sha(canonical(rows)), "actions": answer}


def replay(stage, guard):
    data = load(GRADE)
    pack = load(HOME / "cross-pack.json")
    require(
        sha(canonical(pack)) == data["pack"] and data["freeze"] == sha(LOCK.read_bytes()),
        "seal first",
    )
    modes = ("daily",) if stage in ("safe", "release") else ("daily", "strict", "balanced")
    dest = path(stage)
    runs = {}
    for mode in modes:
        codes, timing = apply(pack, data["requests"], mode)
        if dest.exists():
            timing = load(dest)["runs"][mode]["time_ms"]
        runs[mode] = {
            "actions": codes,
            "time_ms": timing,
            "requests": len(codes),
            "extra_generation": 0,
            "nli": 0,
        }
    save(
        dest,
        {
            "version": __version__,
            "guard": guard,
            "label": stage,
            "pack": data["pack"],
            "primary": sha(GRADE.read_bytes()),
            "runs": runs,
            "controls": probe(),
        },
    )
    print(stage, len(pack["rows"]), "requests checked in", len(runs), "modes")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--history", action="store_true")
    g.add_argument("--controls", action="store_true")
    a = p.parse_args()
    if a.controls:
        controls()
    else:
        stage = VERSIONS[__version__]
        guard = provenance(stage)
        for key in ("safe", stage) if stage == "candidate" else (stage,):
            context = (
                patch.object(claim_guard, "REQUIRE_WITNESS", False)
                if key == "safe"
                else nullcontext()
            )
            with context:
                if a.history:
                    history(key)
                else:
                    replay(key, guard)
