"""Paired counts and delivery proof for the frozen role and effect challenge."""

import argparse
from collections import Counter

from scripts.public_eval import link_history, link_reliability, link_wire
from scripts.public_eval import link_ledger as ledger
from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.link_metrics import decide
from scripts.public_eval.owner_metrics import PRIMARY, stats, within
from scripts.public_eval.owner_stress import contrast
from scripts.public_eval.semantic_runner import save

REPORT = PUBLIC / "link-evaluation.json"
STRESS = PUBLIC / "link-stress.json"
SHIP = PUBLIC / "link-shipping.json"


def pick(rows):
    return {k: stats(rows, k) for k in PRIMARY}


def summary(rows):
    history = link_history.read()
    choice = decide(rows, history["cohorts"])
    reader, sensitivity = link_reliability.readers(rows)
    methods = [ledger.method(k, s) for k in PRIMARY for s in ledger.NAMES]
    scores = {k: stats(rows, k) for k in methods}
    cuts = {}
    for name in (
        "small",
        "large",
        "discussion",
        "briefing",
        "plain",
        "numeric",
        "many",
        "one",
        "three",
        "two",
    ):
        portion = [
            r
            for r in rows
            if name
            in (
                r["model"],
                r["source"],
                "plain" if r["plain"] else "numeric",
                ("many" if len(r["refs"]) > 1 else "one") if r["refs"] else "absent",
                "three" if r["people"] >= 3 else "two",
            )
        ]
        cuts[name] = pick(portion)
    bounds = {
        k: interval(rows, rows, "candidate", k)
        for k in ("base", "current", "balanced", "strict", "current_strict", "candidate_strict")
    }
    shifts = Counter()
    for r in rows:
        if r["current"] != r["candidate"]:
            shifts[("stop." if r["candidate"] == "stop" else "show.") + r["grade"]] += 1
    primary = load(link_wire.GRADE)
    report = dict(
        choice,
        readers=reader,
        sensitivity=sensitivity,
        groups=len({r["key"] for r in rows}),
        scores=scores,
        cuts=cuts,
        intervals=bounds,
        changed=dict(shifts),
        unique=primary["unique"],
        current_budget=within(scores["current"], scores["base"]),
        fingerprints={
            f.stem: sha(f.read_bytes())
            for f in (
                ledger.TABLE,
                link_wire.SECOND,
                link_wire.CONTROL,
                link_wire.REPEAT,
                link_wire.GEN,
                link_wire.GRADE,
            )
        },
    )
    return report, history


def stress(rows):
    return {
        "source": sha(REPORT.read_bytes()),
        "pairs": {
            old + "." + new: contrast(rows, old, new)
            for old, new in (("base", "current"), ("base", "candidate"), ("current", "candidate"))
        },
    }


def delivery(rows, choice):
    proof = load(ledger.LIVE)
    require(
        proof["labels"] == sha(link_wire.GRADE.read_bytes())
        and proof["subtypes"] == sha(link_wire.TYPES.read_bytes())
        and set(proof["states"]) == {"release"},
        "wrong release evidence",
    )
    ledger.apply(rows, proof["states"]["release"], "release")
    extra = Counter()
    for r in rows:
        require(
            r["release"] == r[choice]
            and r["release_net"] == r[choice + "_net"]
            and r["release_balanced"] == r[choice + "_balanced"]
            and r["release_calls"] == r[choice + "_calls"]
            and r["release_strict"] == r["candidate_strict"],
            "delivery action changed",
        )
        if r["release_notice"] != r[choice + "_notice"] and r["release"] == "pass":
            extra["new" if r["release_notice"] else "lost"] += 1
    return {
        "selected": choice,
        "report": sha(REPORT.read_bytes()),
        "wire": sha(ledger.LIVE.read_bytes()),
        "controls": link_reliability.check_controls(choice),
        "earlier": link_history.read(choice),
        "daily": stats(rows, "release"),
        "warnings": dict(extra),
        "strict": stats(rows, "release_strict"),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for k in ("capture", "release"):
        g.add_argument("--" + k, action="store_true")
    a = p.parse_args()
    if a.capture:
        ledger.record(ledger.TABLE)
    rows = ledger.data()
    results, earlier = summary(rows)
    if a.capture:
        save(REPORT, results)
        save(link_history.PRIOR, earlier)
    require(results == load(REPORT) and earlier == load(link_history.PRIOR), "changed study")
    paired = stress(rows)
    if a.capture:
        save(STRESS, paired)
    require(load(STRESS) == paired, "changed sensitivity")
    for k, s in results["scores"].items():
        print(
            k,
            s["miss"],
            s["R"],
            s["false"],
            s["A"],
            s["by_kind"]["T"],
            s["by_kind"]["C"],
            s["types"]["暗因"],
        )
    print("gate", results["gate"], "choice", results["release"])
    if not a.capture:
        if a.release:
            ledger.record(ledger.LIVE, True)
            link_reliability.capture()
        receipt = delivery(rows, results["release"])
        if a.release:
            save(SHIP, receipt)
        require(receipt == load(SHIP), "changed delivery")
        print("release", receipt["daily"])


if __name__ == "__main__":
    main()
