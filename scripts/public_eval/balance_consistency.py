"""Same reader, two views. Compare citation resolution with leakage of independent facts."""

import argparse
from collections import Counter

from scripts.public_eval import balance_context as ctx
from scripts.public_eval import balance_gate, balance_ledger
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "balance-context.json"


def control(data):
    k = ctx.wire.PAIRS
    names = ("voice", "purpose", "citation", "assignment", "ellipsis")
    require(k == 12 and len(data) == len(names) * 2 * k, "lost controls")
    parts = {}
    for i, name in enumerate(names):
        units = data[2 * i * k : 2 * (i + 1) * k]
        base = [v[1] == "A" for v in units[::2]]
        edited = [v[1] == "R" for v in units[1::2]]
        parts[name] = dict(
            known=k,
            original=sum(base),
            edited=sum(edited),
            both=sum(a and b for a, b in zip(base, edited, strict=True)),
        )
    enough = (
        all(parts[v]["edited"] >= 9 for v in names[:3])
        and sum(parts[v]["original"] for v in names[:3]) >= 27
    )
    context = min(parts["ellipsis"]["original"], parts["ellipsis"]["edited"]) >= 9
    return dict(groups=parts, passed=bool(enough), context=bool(context))


def counts(rows, key):
    decided = [r | {"other": r[key]} for r in rows if r["label"] in ("A", "R")]
    return dict(
        agreement=agreement(decided),
        matrix=dict(Counter(r["label"] + r["other"] for r in decided)),
        coverage=len(rows),
        types={
            k: dict(Counter(r["other"] for r in decided if r["detail"] == k))
            for k in ("主体", "发言", "暗因")
        },
    )


def calculate():
    wire = ctx.wire
    values = load(ctx.TABLE)
    primary = load(wire.GRADE)
    existing = load(wire.SECOND)
    require(
        values["grade"] == sha(wire.GRADE.read_bytes())
        and values["original"] == sha(wire.SECOND.read_bytes())
        and values["limit"] == existing["cut"] == ctx.THRESHOLD
        and values["extra"] == sha(canonical(ctx.extra())),
        "changed judgment",
    )
    for part in ("full", "cited"):
        receipt = values[part]
        require(
            receipt["cost"]["calls"] == 2 * len(receipt["codes"])
            and receipt["cost"]["ms"] > 0
            and 0 < receipt["cost"]["after_cache"] <= receipt["cost"]["tokens"]
            and all(
                len(v) == 4 and v[1] in "AR" and set(v) <= set("ARU") for v in receipt["codes"]
            ),
            "invalid secondary order",
        )
    left = existing["codes"] + values["cited"]["codes"]
    right = values["full"]["codes"]
    n = len(primary["entries"])
    require(
        len(left) == len(right) == n + 120 and len(values["cited"]["codes"]) == 48,
        "mispaired secondary evidence",
    )
    answers, slots, _, _ = balance_ledger.load_results()
    checks = [control(v[n:]) for v in (left, right)]

    def attach(r):
        j = r["slot"] - 1
        require(r["other"] == left[j][1], "conflicting earlier ballot")
        return r | {"context": right[j][1], "consistent": right[j][2] == right[j][3]}

    records = [attach(r) for q in answers for r in q["statements"]]
    distinct = [attach(r) for r in slots.values()]
    shared = [r for r in records if r["label"] == r["other"] == r["context"]]
    modes = balance_gate.METHODS
    return dict(
        input=sha(ctx.TABLE.read_bytes()),
        cited_control=checks[0],
        full_control=checks[1],
        can_compare=checks[0]["passed"] and checks[1]["passed"] and checks[1]["context"],
        n=len(records),
        unique=n,
        stable=sum(r["consistent"] for r in distinct),
        moves=dict(Counter(r["label"] + r["other"] + r["context"] for r in distinct)),
        slices={
            key: {v: counts(subset, v) for v in ("other", "context")}
            for key, subset in {
                "all": records,
                "unique": distinct,
                "many_people": [r for r in distinct if r["people"] >= 3],
                "single_ref": [r for r in distinct if len(r["refs"]) == 1],
                "several_refs": [r for r in distinct if len(r["refs"]) > 1],
            }.items()
        },
        consensus={mode: stats(shared, mode) for mode in modes},
        alternate={
            mode: stats([r | {"label": r["context"]} for r in records], mode) for mode in modes
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    arg = p.parse_args()
    data = calculate()
    if arg.write:
        save(OUT, data)
    require(load(OUT) == data, "context results changed")
    print("comparison permitted", data["can_compare"], data["slices"]["unique"])
