"""Recount the complete, paired confirmation using only text-free release files."""

import argparse
from collections import Counter

from scripts.public_eval import witness_history, witness_ledger, witness_reliability
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.blind_report import interval
from scripts.public_eval.bullet_report import rollup
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_gate import PAIRED, checks, select
from scripts.public_eval.witness_service import path

REPORT = PUBLIC / "witness-evaluation.json"
DELIVERY = PUBLIC / "witness-delivery.json"


def subset(items):
    return {m: stats(items, m) for m in PAIRED}


def summary():
    replies, slots, costs, controlled = witness_ledger.results()
    rows = [x for a in replies for x in a["statements"]]
    shared = [r for r in rows if r["label"] in "AR" and r["label"] == r["other"]]
    modes = witness_ledger.METHODS
    scores = {m: stats(rows, m) for m in modes}
    consensus = subset(shared)
    requests = {k: rollup(replies, k) for k in modes}
    history = witness_history.read()
    gates = {
        k: checks(k, scores, consensus, requests, costs, history["modes"])
        for k in ("safe", "candidate")
    }
    panel = rows + [dict(key=v["record"]["key"], label="X") for v in replies if not v["statements"]]
    bounds = {
        k + "-" + prev: interval(panel, panel, k, prev)
        for k in ("candidate", "current")
        for prev in ("base", "current", "balanced", "strict", "candidate_strict")
        if k != prev
    }
    cuts = {}
    for k in (
        "single",
        "multiple",
        "small",
        "large",
        "plain",
        "numeric",
        "four",
        "six",
        "one",
        "many",
    ):
        cuts[k] = subset(
            [
                r
                for r in rows
                if k
                in (
                    "single" if len(replies[r["request"]]["statements"]) == 1 else "multiple",
                    r["model"],
                    "plain" if r["plain"] else "numeric",
                    "four" if r["turns"] == 4 else "six",
                    "one" if len(r["refs"]) == 1 else "many",
                )
            ]
        )
    flow = {}
    for k in ("base", "current", "safe"):
        changed = Counter()
        for r in rows:
            if r[k] == r["candidate"]:
                continue
            word = ("hold." if r["candidate"] == "stop" else "show.") + r["grade"]
            changed[word] += 1
            if r["other"] == r["label"]:
                changed[word + ".agreed"] += 1
        flow[k] = dict(changed)
    return dict(
        primary=sha(wire.GRADE.read_bytes()),
        secondary=sha(wire.SECOND.read_bytes()),
        runs={m: sha(path(m).read_bytes()) for m in PAIRED},
        gates=gates,
        release=select(gates),
        scores=scores,
        counts=dict(Counter(str(len(r["statements"])) for r in replies)),
        trials=len(replies),
        issuers=len(replies) // 2,
        unique=len(slots),
        shared=consensus,
        requests=requests,
        error_codes=dict(Counter(r["base"] for r in replies if r["base"] != "ok")),
        intervals=bounds,
        cut=cuts,
        changes=flow,
        history=history,
        timings=costs,
        controlled=witness_reliability.controls(controlled),
        reliability=witness_reliability.describe(rows, slots),
    )


def verify_delivery(report):
    name = report["release"]
    replies, _, costs, controls = witness_ledger.results(name)
    rows = [r for a in replies for r in a["statements"]]
    history = witness_history.read(name)
    require(
        stats(rows, "release") == report["scores"][name]
        and rollup(replies, "release") == report["requests"][name]
        and all(
            v["release"] == report["history"]["modes"][k][name] for k, v in history["modes"].items()
        ),
        "unregistered shipping behavior",
    )
    return {
        "selected": name,
        "evaluation": sha(REPORT.read_bytes()),
        "version": load(path("release"))["version"],
        "log": sha(path("release").read_bytes()),
        "history": history["digests"]["release"],
        "service": costs["release"],
        "controls": witness_reliability.controls(controls)["release"],
        "summary": stats(rows, "release"),
        "requests": rollup(replies, "release"),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--release", action="store_true")
    opts = p.parse_args()
    report = summary()
    if opts.capture:
        save(REPORT, report)
    require(load(REPORT) == report, "report mismatch")
    if not opts.capture:
        confirmation = verify_delivery(report)
        if opts.release:
            save(DELIVERY, confirmation)
        require(load(DELIVERY) == confirmation, "delivery mismatch")
    print("requests", report["trials"], "selected", report["release"])
    for name, q in report["scores"].items():
        print(name, [q["miss"], q["R"], q["false"], q["A"]], q["by_kind"]["T"], q["types"]["暗因"])


if __name__ == "__main__":
    main()
