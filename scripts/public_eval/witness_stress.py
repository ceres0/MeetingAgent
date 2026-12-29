"""Paired diagnostics, never used to choose a version. Preserve all company clusters."""

import argparse
from collections import Counter

from scripts.public_eval import witness_ledger as ledger
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_stress import contrast
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_report import REPORT

OUT = PUBLIC / "witness-stress.json"


def structural(rows, before, after):
    values = []
    for row in rows:
        if row["label"] not in "AR":
            continue
        a, b = row[before], row[after]
        if a == b:
            continue
        values.append((row["key"], row["label"], row["other"], row["basis"], a, b))
    changed = Counter()
    for _, main, reader, basis, x, _ in values:
        sign = "new_hold" if x == "pass" else "restored"
        changed[f"{sign}.{main}"] += 1
        if main == reader:
            changed[f"{sign}.{main}.agreed"] += 1
        if basis == "D":
            changed[f"{sign}.{main}.direct"] += 1
    return dict(changed)


def analyze():
    answers, _, _, _ = ledger.results()
    rows = [r | {"source": "briefing"} for doc in answers for r in doc["statements"]]
    seen = {r["key"] for r in rows}
    cases = [r["record"] for r in answers if r["record"]["key"] not in seen]
    for r in cases[::2]:
        ghost = {m: "stop" for m in ledger.METHODS} | {m + "_notice": False for m in ledger.METHODS}
        rows.append(r | ghost | dict(label="X", other="X", basis="", refs=[], source="briefing"))
    require(len(set(r["key"] for r in rows)) == len(answers) // 2, "missing cluster")
    result = {}
    for baseline, method in (("base", "current"), ("base", "candidate"), ("current", "candidate")):
        result[baseline + "-" + method] = contrast(rows, baseline, method) | {
            "changed": structural(rows, baseline, method)
        }
    return {"input": sha(REPORT.read_bytes()), "matched": result}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    data = analyze()
    if a.capture:
        save(OUT, data)
    require(load(OUT) == data, "different conditional diagnostics")
    for key, res in data["matched"].items():
        print(key, res["equal_capacity"]["quota"], res["changed"])
