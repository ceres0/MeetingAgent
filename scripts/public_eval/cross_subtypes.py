"""Pure diagnostic decomposition of the frozen T/C grades, never a release criterion."""

import argparse
from collections import Counter

from scripts.public_eval.cross_wire import GRADE, HOME, packet
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PATH = PUBLIC / "cross-subtypes.json"
REPORT = PUBLIC / "cross-breakdown.json"
GROUPS = {"T": ("发言", "主体", "共识"), "C": ("显因", "暗因", "条件", "反向")}


def validate(ledger, data):
    require(data["main"] == sha(GRADE.read_bytes()), "wrong main study")
    for (tag, _, _), subtype in zip(ledger["grades"], data["types"], strict=True):
        require(subtype in GROUPS.get(tag, ("",)), "incorrect diagnosis")


def lock():
    ledger = load(GRADE)
    data = {"main": sha(GRADE.read_bytes()), "types": [""] * len(ledger["grades"])}
    notes = load(HOME / "cross-main.json")
    for (_, slots), note in zip(packet()[1], notes, strict=True):
        for i in slots:
            require(ledger["grades"][i] == note[:3], "different main label")
            if note[0] in GROUPS:
                data["types"][i] = note[3][:2]
    validate(ledger, data)
    save(PATH, data)
    print(Counter(v for v in data["types"] if v))


def table():
    from scripts.public_eval.cross_report import read

    ledger = load(GRADE)
    data = load(PATH)
    validate(ledger, data)
    rows = read(True)
    counts = {}
    for types in [*[(t,) for values in GROUPS.values() for t in values], ("暗因", "显因")]:
        selected = [r for r, t in zip(rows, data["types"], strict=True) if t in types]
        counts["+".join(types)] = {
            "risks": len(selected),
            "groups": len({r["key"] for r in selected}),
            "both_risk": sum(r["other"] == "R" for r in selected),
            "miss": {
                m: sum(r[m] == "pass" for r in selected)
                for m in (
                    "base",
                    "first",
                    "candidate",
                    "strict",
                    "balanced",
                    "new_strict",
                    "structure",
                )
            },
        }
    return counts


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--lock", action="store_true")
    g.add_argument("--record", action="store_true")
    a = p.parse_args()
    if a.lock:
        lock()
    else:
        counts = table()
        if a.record:
            save(REPORT, counts)
        require(load(REPORT) == counts, "different diagnostic")
        for k, v in counts.items():
            print(k, v)
