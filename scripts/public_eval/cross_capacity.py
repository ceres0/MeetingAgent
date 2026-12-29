"""Conditional diagnostic, not a policy or a deployment gate."""

import argparse
import math
from collections import Counter, defaultdict
from fractions import Fraction

from scripts.public_eval.cross_report import read
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "cross-capacity.json"


def law(size, risk, pick):
    require(0 <= risk <= size and 0 <= pick <= size, "pool size")
    return {
        i: Fraction(math.comb(risk, i) * math.comb(size - risk, pick - i), math.comb(size, pick))
        for i in range(max(0, pick - (size - risk)), min(pick, risk) + 1)
    }


def quantile(data, level):
    c = Fraction()
    for n, weight in sorted(data.items()):
        c += weight
        if c >= level:
            return n
    raise ValueError("incomplete distribution")


def analysis(rows):
    groups = defaultdict(list)
    for idx, r in enumerate(rows):
        if r["base"] == "stop" or r["label"] == "X":
            continue
        if r["new_strict"] == "stop":
            groups[r["source"] + "." + r["size"]].append((idx, r))
        else:
            require(r["candidate"] == "pass", "outside strict candidate pool")
    result = {}
    selected = Counter()
    fixed = Counter()
    expected = Counter()
    distribution = {0: Fraction(1)}
    for name, group in sorted(groups.items()):
        labels = Counter(r["label"] for _, r in group)
        chosen = Counter(r["label"] for _, r in group if r["candidate"] == "stop")
        k = sum(chosen.values())
        ordered = sorted(group, key=lambda x: (len(x[1]["refs"]), x[0]))
        reference = Counter(r["label"] for _, r in ordered[:k])
        selected.update(chosen)
        fixed.update(reference)
        expected.update({label: Fraction(n * k, len(group)) for label, n in labels.items()})
        step = law(len(group), labels["R"], k)
        total = defaultdict(Fraction)
        for a, b in distribution.items():
            for i, v in step.items():
                total[a + i] += b * v
        distribution = total
        result[name] = {
            "pool": dict(labels),
            "fixed": dict(reference),
            "candidate": dict(chosen),
            "quota": k,
        }
    require(
        sum(distribution.values()) == 1
        and sum(n * w for n, w in distribution.items()) == expected["R"],
        "invalid conditional comparison",
    )
    return {
        "pool": sum(map(len, groups.values())),
        "quota": sum(selected.values()),
        "strata": result,
        "candidate": dict(selected),
        "fewest_first": dict(fixed),
        "random": {k: round(float(expected[k]), 3) for k in "ARU"},
        "range": [
            quantile(distribution, Fraction(1, 40)),
            quantile(distribution, Fraction(39, 40)),
        ],
        "flexible": sum(0 < r["quota"] < sum(r["pool"].values()) for r in result.values()),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    data = read(True)
    observed = analysis(data)
    if p.parse_args().write:
        save(OUT, observed)
    require(load(OUT) == observed, "different comparison")
    print(observed)
