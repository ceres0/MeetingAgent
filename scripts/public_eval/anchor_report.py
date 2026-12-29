"""Reconstruct the sealed, text-free primary comparison and delivery receipt."""

import argparse
from collections import Counter
from unittest.mock import patch

from scripts.public_eval import anchor_boundaries as boundaries
from scripts.public_eval import anchor_gate as gate
from scripts.public_eval import anchor_ledger as ledger
from scripts.public_eval import anchor_regression as history
from scripts.public_eval import anchor_service as service
from scripts.public_eval import anchor_wire as wire
from scripts.public_eval import clause_capacity as allocation
from scripts.public_eval import clause_report as six
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "anchor-evaluation.json"
READERS = PUBLIC / "anchor-readers.json"
DELIVERY = PUBLIC / "anchor-delivery.json"
SOURCE = PUBLIC / "anchor-source-qa.md"


def columns(rows):
    return {m: stats(rows, m) for m in gate.METHODS}


def indicators(answers):
    return {m: six.request_metrics(answers, m) for m in gate.METHODS}


def segments(answers, rows):
    result = {}
    for tag in (
        "company",
        "panel",
        "visit",
        "discussions",
        "small",
        "large",
        "role",
        "effect",
        "plain",
        "numeric",
        "single",
        "multiple",
        "three",
        "two",
        "one_ref",
        "many_refs",
        "exchange",
        "extended",
    ):
        view = []
        for r in rows:
            k = r["source"]
            if tag in (
                k,
                "discussions" if k != "company" else k,
                r["model"],
                r["question"],
                "plain" if r["plain"] else "numeric",
                "single" if len(answers[r["request"]]["statements"]) == 1 else "multiple",
                "three" if r["people"] >= 3 else "two",
                "one_ref" if len(r["refs"]) == 1 else "many_refs",
                "exchange" if r["turns"] <= 4 else "extended",
            ):
                view.append(r)
        result[tag] = columns(view)
    return result


def flows(rows, mode, reference):
    changes = Counter()
    for r in rows:
        if r[mode] == r[reference]:
            continue
        action = "withdraw" if r[mode] == "stop" else "recover"
        changes[action + "." + r["label"]] += 1
        if r["detail"]:
            changes[action + "." + r["detail"]] += 1
        if r["label"] in "AR" and r["label"] == r["other"]:
            changes[action + ".agreed." + r["label"]] += 1
    return dict(changes)


def calculate():
    answers, slots, fees, probes = ledger.load_results()
    rows = [v for q in answers for v in q["statements"]]
    shared = [v for v in rows if v["label"] in "AR" and v["label"] == v["other"]]
    scores = columns(rows)
    overlap = columns(shared)
    requests = indicators(answers)
    prior = history.calculate()
    require(prior == load(history.LATEST), "history changed")
    checks, selected = gate.decide(scores, requests, overlap, fees, prior["gate"])
    edge = boundaries.verify()
    clean = [q for q in answers if q["record"]["key"] not in edge]
    remainder = [r for q in clean for r in q["statements"]]
    affected = [r for r in rows if r["key"] in edge and r["turns"] in r["refs"]]
    result = {
        "freeze": ledger.FROZEN,
        "readings": sha(wire.GRADE.read_bytes()),
        "second": sha(wire.SECOND.read_bytes()),
        "review": sha(SOURCE.read_bytes()),
        "history": sha(history.LATEST.read_bytes()),
        "runs": {k: sha(service.target(k).read_bytes()) for k in ("old", "previous", "candidate")},
        "fees": sha(service.fees("candidate").read_bytes()),
        "control": sha(service.INDEX.read_bytes()),
        "windows": len(answers) // 2,
        "requests_total": len(answers),
        "statements": len(rows),
        "unique": len(slots),
        "with_valid_rows": len({v["key"] for v in rows}),
        "sizes": dict(Counter(str(len(q["statements"])) for q in answers)),
        "formats": dict(Counter(q["record"]["state"] for q in answers)),
        "hearing": dict(Counter(r["basis"] for r in rows)),
        "scores": scores,
        "shared": overlap,
        "requests": requests,
        "costs": fees,
        "status": dict(Counter(r["previous"] for r in answers)),
        "cuts": segments(answers, rows),
        "by_source": {
            k: indicators([q for q in answers if q["record"]["source"] == k])
            for k in wire.inputs.USE
        },
        "boundaries": {
            "ledger": sha(boundaries.OUT.read_bytes()),
            "affected_requests": len(answers) - len(clean),
            "quoted": columns(affected),
            "remaining": columns(remainder),
            "remaining_requests": indicators(clean),
        },
        "decisions": checks,
        "selected": selected,
        "trials": {m: six.trials(answers, m, "previous") for m in (*gate.ARMS, *gate.FIXED)},
        "change": {
            m: {k: flows(rows, m, k) for k in (*gate.BASES, *gate.FIXED)}
            for m in (*gate.ARMS, "previous")
        },
    }
    with wire.study(), patch.object(six.gate, "PRIMARY", gate.METHODS):
        labels = six.audit(rows, slots)
    diagnosis = dict(
        input=sha(canonical(result)),
        probes=six.controls(probes),
        readers=labels,
        disagreement={
            m: {base: allocation.sharp(rows, m, base) for base in (*gate.BASES, *gate.FIXED)}
            for m in (*gate.ARMS, "previous")
        },
    )
    return result, diagnosis


def delivery(report):
    selected = report["selected"]
    answers, _, fees, controls = ledger.load_results(selected)
    rows = [v for q in answers for v in q["statements"]]
    previous = history.current()
    deployed = load(history.RELEASE)
    reference = previous["disabled"] if selected == "previous" else previous["runs"][selected]
    require(
        deployed
        == dict(
            count=len(reference),
            mode=selected,
            outputs=sha(canonical(reference)),
            ledger=sha(history.LATEST.read_bytes()),
        ),
        "unexpected historical decisions",
    )
    require(
        stats(rows, "delivery") == report["scores"][selected]
        and six.request_metrics(answers, "delivery") == report["requests"][selected],
        "decision mismatch",
    )
    return dict(
        version=load(service.target("delivery"))["version"],
        selected=selected,
        history_digest=sha(history.RELEASE.read_bytes()),
        history_count=len(reference),
        test_count=len(answers),
        input=sha(OUT.read_bytes()),
        build=sha(service.target("delivery").read_bytes()),
        measurement=sha(service.fees("delivery").read_bytes()),
        cost=fees["delivery"],
        scores=stats(rows, "delivery"),
        requests=six.request_metrics(answers, "delivery"),
        controls=six.controls(controls)["delivery"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--release", action="store_true")
    a = p.parse_args()
    result, audit = calculate()
    if a.capture:
        save(OUT, result)
        save(READERS, audit)
    require(result == load(OUT) and audit == load(READERS), "changed published indicators")
    if not a.capture:
        final = delivery(result)
        if a.release:
            save(DELIVERY, final)
        require(load(DELIVERY) == final, "new delivery")
    print("selected", result["selected"], result["formats"], result["sizes"])
    for key, t in result["scores"].items():
        y = result["requests"][key]
        print(
            key,
            t["miss"],
            t["R"],
            t["false"],
            t["A"],
            t["types"]["主体"],
            t["types"]["暗因"],
            y["risk_visible"],
            y["only_supported_and_useful"],
        )
