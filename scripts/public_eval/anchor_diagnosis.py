"""Do not confuse consistency, five-way classification and independent adjudication."""

import argparse
import math
from collections import Counter

from scripts.public_eval import anchor_ledger as ledger
from scripts.public_eval import anchor_report, anchor_typeread, anchor_wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "anchor-types.json"


def read(code):
    label, order, gap = code
    require(
        label in tuple(anchor_typeread.KINDS)
        and len(order) == 5
        and set(order) <= set(anchor_typeread.KINDS)
        and type(gap) in (int, float)
        and math.isfinite(gap)
        and gap >= 0,
        "invalid five-way score",
    )
    return label, order.count(label) >= 3 and gap >= 0.75


def expected(item):
    if item["label"] == "U":
        return "U"
    if item["label"] == "A":
        return "A"
    return {"主体": "T", "发言": "V", "暗因": "C"}.get(item["detail"], "O")


def interventions(values):
    n = anchor_wire.PAIRS
    require(len(values) == 8 * n, "intervention count")
    controls = {}
    for i, label in enumerate("VCOT"):
        group = values[2 * i * n : 2 * (i + 1) * n]
        a, b = group[::2], group[1::2]
        controls[label] = dict(
            original=dict(Counter(x for x, _ in a)),
            changed=dict(Counter(x for x, _ in b)),
            both=sum(x[0] == "A" and y[0] == label for x, y in zip(a, b, strict=True)),
            stable=sum(s for _, s in group),
        )
    passed = (
        all(controls[k]["changed"].get(k, 0) >= 9 for k in "VTC")
        and sum(v["original"].get("A", 0) for v in controls.values()) >= 36
    )
    return controls, passed


def summarize(natural):
    primary = Counter()
    match = Counter()
    distribution = Counter()
    by_target = Counter()
    for row, label, _stable in natural:
        tag = expected(row)
        primary[tag] += 1
        distribution[tag + label] += 1
        if tag == label:
            match[tag] += 1
        by_target[label] += 1
    known = [dict(label=expected(r), other=k) for r, k, _ in natural if r["label"] != "U"]
    return {
        "n": len(natural),
        "matrix": dict(distribution),
        "agreement": agreement(known),
        "primary": dict(primary),
        "categories": dict(by_target),
        "same": dict(match),
        "exact_target": {
            key: {"confirmed": match[key], "marked": primary[key], "predicted": by_target[key]}
            for key in ("V", "T", "C")
        },
    }


def study():
    _, unique, _, _ = ledger.load_results()
    table = load(anchor_typeread.TABLE)
    n = len(unique)
    require(
        table["first"] == sha(anchor_wire.GRADE.read_bytes())
        and table["calls"] == 5 * len(table["codes"])
        and table["checks"] == 3
        and 0 < table["shared"] <= table["tokens"]
        and table["ms"] > 0,
        "different five-way panel",
    )
    values = list(map(read, table["codes"]))
    probes, qualified = interventions(values[n:])
    main = [(unique[j], *value) for j, value in enumerate(values[:n], 1)]
    probes_0 = {}
    for name in ("instruction", "accepted"):
        baseline = load(PUBLIC / ("anchor-probe-" + name + ".json"))
        require(
            baseline["order"]
            == sha(
                canonical(
                    [r["key"] for r in anchor_typeread.contrasts(request=name == "instruction")]
                )
            )
            and len(baseline["codes"]) == 24,
            "changed confirmation preflight",
        )
        hits = [read(v)[0] for v in baseline["codes"]]
        probes_0[name] = dict(
            score=sum(label == ("A" if not i % 2 else "T") for i, label in enumerate(hits)),
            plain=dict(Counter(hits[::2])),
            changed=dict(Counter(hits[1::2])),
        )
    return dict(
        votes=sha(anchor_typeread.TABLE.read_bytes()),
        primary=sha(anchor_report.OUT.read_bytes()),
        cost={k: table[k] for k in ("calls", "checks", "ms", "tokens", "shared")},
        diagnostic_usable=qualified,
        controls=probes,
        calibration=probes_0,
        all=summarize(main),
        stable=summarize([v for v in main if v[2]]),
        confirmed_binary=summarize([v for v in main if v[0]["label"] == v[0]["other"]]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    arg = p.parse_args()
    result = study()
    if arg.write:
        save(OUT, result)
    require(result == load(OUT), "type audit drift")
    print(result["diagnostic_usable"], result["all"]["agreement"], result["all"]["exact_target"])
