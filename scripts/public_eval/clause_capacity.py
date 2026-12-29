"""Compare extra withdrawals at matched capacity, keeping recoveries separate."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction

from scripts.public_eval import clause_gate, clause_ledger, clause_report
from scripts.public_eval.cross_capacity import law, quantile
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "clause-capacity.json"
ORDERS = {"fewest": 1, "first": 0, "most": -1}


def pool(rows):
    shared = defaultdict(list)
    overflow = []
    for i, r in enumerate(rows):
        if r["previous"] == "stop":
            continue
        if r["new_strict"] != "stop":
            if not any(r[k] == "stop" for k in clause_gate.CANDIDATES):
                continue
            overflow.append(i)
        key = ".".join(r[k] for k in ("source", "question", "model"))
        shared[key].append((i, r))
    return shared, len(overflow)


def vector(items):
    counts = Counter(r["label"] for _, r in items)
    require(set(counts) <= set("ARU"), "invalid safety label")
    return {k: counts[k] for k in "ARU"}


def analysis(rows, mode):
    strata, overflow = pool(rows)
    total = Counter()
    fixed = {k: Counter() for k in ORDERS}
    expected = Counter()
    distribution = {0: Fraction(1)}
    variation = {}
    for name, group in sorted(strata.items()):
        labels = vector(group)
        chosen = vector([(i, r) for i, r in group if r[mode] == "stop"])
        k = sum(chosen.values())
        total.update(chosen)
        expected.update({v: Fraction(n * k, len(group)) for v, n in labels.items()})
        record = {"quota": k, "pool": labels, "choice": chosen}
        for key, weight in ORDERS.items():
            order = sorted(group, key=lambda x: (weight * len(x[1]["refs"]), x[0]))
            record[key] = vector(order[:k])
            fixed[key].update(record[key])
        variation[name] = record
        step = law(len(group), labels["R"], k)
        joined = defaultdict(Fraction)
        for a, prob in distribution.items():
            for b, value in step.items():
                joined[a + b] += prob * value
        distribution = joined

    restored = vector(
        [(i, r) for i, r in enumerate(rows) if r["previous"] == "stop" and r[mode] != "stop"]
    )
    quota = sum(total.values())
    require(
        sum(distribution.values()) == 1
        and sum(i * w for i, w in distribution.items()) == expected["R"]
        and sum(expected.values()) == quota
        and all(sum(v.values()) == quota for v in fixed.values()),
        "conditional draw mismatch",
    )
    for k in "ARU":
        change = sum(
            (int(r[mode] == "stop") - int(r["previous"] == "stop")) for r in rows if r["label"] == k
        )
        require(total[k] - restored[k] == change, "net change mismatch")
    return {
        "pool": sum(map(len, strata.values())),
        "overflow": overflow,
        "quota": quota,
        "restored": restored,
        "choice": {k: total[k] for k in "ARU"},
        **{key: {k: v[k] for k in "ARU"} for key, v in fixed.items()},
        "random": {k: round(float(expected[k]), 4) for k in "ARU"},
        "central95": [quantile(distribution, Fraction(q, 40)) for q in (1, 39)],
        "at_least": round(float(sum(p for i, p in distribution.items() if i >= total["R"])), 6),
        "strata": variation,
        "flexible": sum(0 < r["quota"] < sum(r["pool"].values()) for r in variation.values()),
    }


def sharp(rows, mode, baseline="previous"):
    """Each disagreement can favor a different version. This is stricter than assigning all to R or A."""
    fixed = Counter()
    free = Counter()
    for r in rows:
        if r[mode] == r[baseline]:
            continue
        d = "withheld" if r[mode] == "stop" else "restored"
        if r["label"] in ("A", "R") and r["label"] == r["other"]:
            fixed[d + "." + r["label"]] += 1
        else:
            free[d] += 1
    confirmed_risk = fixed["withheld.R"] - fixed["restored.R"]
    confirmed_cost = fixed["withheld.A"] - fixed["restored.A"]
    delta = confirmed_risk - confirmed_cost
    return {
        "fixed": dict(fixed),
        "disputed": dict(free),
        "risk_reduction": [confirmed_risk - free["restored"], confirmed_risk + free["withheld"]],
        "extra_wrong": [confirmed_cost - free["restored"], confirmed_cost + free["withheld"]],
        "error_reduction": [delta - free.total(), delta + free.total()],
    }


def compare(rows, selected):
    agreed = [r for r in rows if r["label"] in "AR" and r["label"] == r["other"]]
    return {
        key: {
            "all": analysis(rows, key),
            "agreed": analysis(agreed, key),
            "bounds": {base: sharp(rows, key, base) for base in clause_gate.PREVIOUS},
        }
        for key in dict.fromkeys([*clause_gate.CANDIDATES, selected])
    }


def report():
    record = load(clause_report.OUT)
    answers, _, _, _ = clause_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    require(
        len(rows) == record["statements"]
        and clause_report.compare(rows) == {k: record["scores"][k] for k in clause_gate.PRIMARY},
        "not the same estimand",
    )
    return {
        "input": sha(clause_report.OUT.read_bytes()),
        "selected": record["selected"],
        "modes": compare(rows, record["selected"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    data = report()
    if parser.parse_args().write:
        save(OUT, data)
    require(load(OUT) == data, "changed allocation")
    for key, result in data["modes"].items():
        print(
            key,
            {k: v for k, v in result["all"].items() if k != "strata"},
            result["bounds"]["previous"],
        )
