"""Compute preregistered gate and independent sensitivity diagnostics from public counts."""

import argparse
from collections import Counter
from unittest.mock import patch

from scripts.public_eval import clause_gate as gate
from scripts.public_eval import clause_ledger as ledger
from scripts.public_eval import clause_regression, clause_wire, witness_reliability
from scripts.public_eval import clause_service as service
from scripts.public_eval.blind_report import interval
from scripts.public_eval.bullet_report import rollup
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "clause-evaluation.json"
EXTRA = PUBLIC / "clause-sensitivity.json"
DELIVERY = PUBLIC / "clause-delivery.json"


def request_metrics(replies, mode):
    # A reply with explicitly partial validation is still displayed. Do
    # not count it as a complete failure or as a full unmodified answer.
    normal = [v | {mode: "ok"} if v[mode] == "partial" else v for v in replies]
    results = rollup(normal, mode)
    results["partial_recovery"] = sum(v[mode] == "partial" for v in replies)
    rows = [
        r
        for reply in replies
        if reply[mode] == "partial"
        for r in reply["statements"]
        if r[mode] == "pass"
    ]
    results["restored"] = dict(Counter(r["label"] for r in rows))
    return results


def compare(items):
    return {k: stats(items, k) for k in gate.PRIMARY}


def trials(replies, mode, base):
    tally = Counter()
    changes = Counter()
    for reply in replies:
        net = 0
        for r in reply["statements"]:
            if r[mode] == r[base]:
                continue
            direction = "new" if r[mode] == "stop" else "restored"
            tally[direction + "." + r["grade"]] += 1
            if r["label"] == r["other"]:
                tally[direction + ".agreed." + r["label"]] += 1
            if r["label"] == "U":
                continue
            net += (1 if r["label"] == "R" else -1) * (1 if direction == "new" else -1)
        changes["improved" if net > 0 else "worse" if net < 0 else "tied"] += 1
    return {"changes": dict(tally), "requests": dict(changes)}


def audit(rows, slots):
    first, second = load(clause_wire.GRADE), load(clause_wire.SECOND)
    raw = second["codes"]
    with patch.multiple(
        witness_reliability.wire, RETESTS=clause_wire.REPEATS, CHECKS=clause_wire.PAIRS
    ):
        controls = witness_reliability.known(first, raw)
        retest = witness_reliability.repeated(slots, first)
    for v, code in zip(second["calibrated"][len(slots) :], raw[len(slots) :], strict=True):
        require(
            set(v) <= set("AR") and len(v) == 2 and code[1] in v, "wrong calibrated intervention"
        )
    known = [r for r in rows if r["label"] in "AR"]
    shared = [r for r in known if r["label"] == r["other"]]
    cuts = {
        "shared": shared,
        "direct": [r for r in known if r["basis"] in "AD"],
        "raw_order": [r for r in shared if r["stable"]],
        "calibrated_order": [r for r in shared if r["calibrated_stable"]],
        "unique": list(slots.values()),
        "without_fragments": [r for r in rows if r["grade"] != "P"],
        "secondary": [r | {"label": r["other"]} for r in rows],
        "unadjusted": [r | {"label": r["raw"]} for r in rows],
    }
    for k in "AR":
        cuts["uncertain_as_" + k] = [
            v if v["label"] == v["other"] else v | {"label": k} for v in rows
        ]
    return {
        "controls": controls,
        "repeated": retest,
        "agreements": {
            "all": agreement(rows),
            "explicit": agreement(known),
            "unadjusted": agreement([v | {"other": v["raw"]} for v in known]),
        },
        "raw_stable": sum(v["stable"] for v in slots.values()),
        "calibrated_stable": sum(v["calibrated_stable"] for v in slots.values()),
        "calibrated_controls": sum(v[0] == v[1] for v in second["calibrated"][len(slots) :]),
        "n": len(slots),
        "grid": dict(Counter(v["label"] + v["other"] for v in rows)),
        "by_kind": {
            k: dict(Counter(v["other"] for v in rows if k in (v["grade"], v["detail"])))
            for k in ("T", "发言", "主体", "C", "暗因", "条件", "S", "O")
        },
        "scores": {k: {m: measure(items, m) for m in gate.PRIMARY} for k, items in cuts.items()},
    }


def controls(data):
    mapped = {
        ("base" if k == "old" else k): {"input": "shared", "actions": rows}
        for k, rows in data.items()
    }
    records = witness_reliability.controls(mapped)
    records["old"] = records.pop("base")
    return records


def intervals(replies, chosen):
    # Preserve an empty cluster when an issuer supplied no scorable output.
    rows = [
        r for reply in replies for r in (reply["statements"] or [reply["record"] | {"label": "X"}])
    ]
    merged = [r | {"key": r["cluster"]} for r in rows]
    return {
        kind: {
            b: interval(panel, panel, chosen, b)
            for b in ("old", "previous", "balanced", "strict", "evidence", "new_strict")
            if b != chosen
        }
        for kind, panel in [("session", rows), ("series", merged)]
    }


def calculate():
    answers, slots, fees, tests = ledger.load_results()
    require(set(fees) == set(gate.ALL), "missing ablation")
    all_rows = [r for q in answers for r in q["statements"]]
    agreed = [r for r in all_rows if r["label"] in "AR" and r["label"] == r["other"]]
    ratings = {m: stats(all_rows, m) for m in gate.ALL}
    requests = {m: request_metrics(answers, m) for m in gate.ALL}
    consensus = compare(agreed)
    regression = clause_regression.read()
    require(regression == load(clause_regression.SUMMARY), "different historical gate")
    gates, selection = gate.decide(ratings, requests, consensus, fees, regression["gate"])
    cuts = {}
    for k in (
        "company",
        "project",
        "monthly",
        "work",
        "role",
        "effect",
        "plain",
        "numeric",
        "multiple",
        "single",
        "small",
        "large",
        "one",
        "many",
        "three",
        "two",
    ):
        part = [
            r
            for r in all_rows
            if k
            in (
                r["source"],
                r["question"],
                r["model"],
                "work" if r["source"] != "company" else "company",
                "plain" if r["plain"] else "numeric",
                "single" if len(answers[r["request"]]["statements"]) == 1 else "multiple",
                "one" if len(r["refs"]) == 1 else "many",
                "three" if r["people"] >= 3 else "two",
            )
        ]
        cuts[k] = compare(part)
    result = {
        "freeze": ledger.FROZEN,
        "primary": sha(clause_wire.GRADE.read_bytes()),
        "secondary": sha(clause_wire.SECOND.read_bytes()),
        "services": {
            k: sha(service.target(k).read_bytes()) for k in ("old", "previous", "candidate")
        },
        "controls": sha(service.INDEX.read_bytes()),
        "decisions": gates,
        "selected": selection,
        "panels": len(answers) // 2,
        "request_count": len(answers),
        "statements": len(all_rows),
        "unique": len(slots),
        "answers": dict(Counter(str(len(q["statements"])) for q in answers)),
        "formats": dict(Counter(r["record"]["state"] for r in answers)),
        "receipts": {k: dict(Counter(r[k] for r in answers)) for k in gate.ALL},
        "scores": ratings,
        "requests": requests,
        "shared": consensus,
        "cuts": cuts,
        "costs": fees,
        "history": sha(clause_regression.SUMMARY.read_bytes()),
        "comparisons": {m: trials(answers, m, "previous") for m in gate.CANDIDATES},
    }
    diagnostic = {
        "probes": controls(tests),
        "readers": audit(all_rows, slots),
        "selected": intervals(answers, selection),
        "ranked": intervals(answers, "ranked") if selection != "ranked" else None,
    }
    return result, diagnostic


def delivery(report):
    m = report["selected"]
    records, _, costs, tests = ledger.load_results(m)
    data = load(clause_regression.DELIVERY)
    history = load(clause_regression.OUTPUT)
    require(
        data["label"] == m
        and data["count"] == len(history["documents"])
        and data["input"] == sha(clause_regression.OUTPUT.read_bytes()),
        "wrong shipped decision",
    )
    if m != "previous":
        require(
            data["outputs"] == sha(canonical(history["runs"][m])), "different historical service"
        )
    rows = [r for q in records for r in q["statements"]]
    require(
        stats(rows, "delivery") == report["scores"][m]
        and request_metrics(records, "delivery") == report["requests"][m],
        "unexpected outcomes",
    )
    return dict(
        version=load(service.target("delivery"))["version"],
        service=sha(service.target("delivery").read_bytes()),
        selected=m,
        old_requests=data["count"],
        fresh_requests=len(records),
        cost=costs["delivery"],
        regression=sha(clause_regression.DELIVERY.read_bytes()),
        metrics=stats(rows, "delivery"),
        checks=controls(tests)["delivery"],
        input=sha(OUT.read_bytes()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--release", action="store_true")
    a = p.parse_args()
    result, extra = calculate()
    if a.capture:
        save(OUT, result)
        save(EXTRA, extra)
    require(result == load(OUT) and extra == load(EXTRA), "inconsistent published metrics")
    if not a.capture:
        receipt = delivery(result)
        if a.release:
            save(DELIVERY, receipt)
        require(load(DELIVERY) == receipt, "delivery differs from report")
    print("selected", result["selected"], "n", result["statements"], result["answers"])
    for k, row in result["scores"].items():
        print(
            k,
            [row["miss"], row["R"], row["false"], row["A"]],
            row["by_kind"]["T"],
            row["types"]["主体"],
            row["types"]["暗因"],
        )
