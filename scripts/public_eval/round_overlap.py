"""Descriptive sensitivity to overlapping speakers and reporting periods.

Choose maximal subsets using metadata only. A different ordering may give
a different size and subset. These correlated runs are not confidence intervals.
"""

import argparse
from collections import Counter
from itertools import combinations
from statistics import median
from urllib.parse import urlsplit

from scripts.public_eval import (
    round_gate as gate,
)
from scripts.public_eval import (
    round_inputs as material,
)
from scripts.public_eval import (
    round_ledger as ledger,
)
from scripts.public_eval import (
    round_report,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

GRAPH = PUBLIC / "round-conflicts.json"
OUT = PUBLIC / "round-overlap.json"
PLAN = PUBLIC / "round-overlap.md"
DRAWS = 256


def capture():
    sample = load(material.SAMPLE)
    require(sha(material.LOCAL.read_bytes()) == sample["provenance"], "different article locations")
    members = []
    addresses = material.pages.urls()
    for info in load(material.LOCAL):
        key = info["id"]
        day, parts, _ = material.speakers.parse(addresses[key], material.pages.read(key))
        require(day == info["day"] and sha(canonical(parts)) == info["body"], "different page")
        members.append(material.speakers.identities(parts))
    edges = [[i, j] for i, j in combinations(range(len(members)), 2) if members[i] & members[j]]
    return dict(plan=sha(PLAN.read_bytes()), sample=sha(material.SAMPLE.read_bytes()), shared=edges)


def groups(links):
    n = len(links)
    seen = set()
    out = [0] * n
    index = 0
    for i in range(n):
        if i in seen:
            continue
        index += 1
        queue = [i]
        while queue:
            v = queue.pop()
            if v in seen:
                continue
            seen.add(v)
            out[v] = index
            queue.extend(links[v] - seen)
    return out


def graph():
    receipt = load(GRAPH)
    sample = load(material.SAMPLE)
    require(
        receipt["plan"] == sha(PLAN.read_bytes())
        and receipt["sample"] == sha(material.SAMPLE.read_bytes()),
        "unregistered graph",
    )
    n = sample["n"]
    links = [set() for _ in range(n)]
    prior = receipt["shared"]
    require(
        prior == sorted(prior) and all(type(v) is int for pair in prior for v in pair),
        "invalid edges",
    )
    for a, b in prior:
        require(0 <= a < b < n and b not in links[a], "invalid incidence")
        links[a].add(b)
        links[b].add(a)
    urls = material.pages.urls()
    bands = [(urlsplit(urls[v[0]]).hostname, v[1][:7]) for v in sample["metadata"]]
    for a, b in combinations(range(n), 2):
        if bands[a] == bands[b]:
            links[a].add(b)
            links[b].add(a)
    require(
        groups(links) == [v[-1] for v in sample["schedule"]],
        "series cannot be recovered from source overlap",
    )
    return links


def select(links, draw):
    order = sorted(range(len(links)), key=lambda i: sha(f"round/disjoint/{draw}/{i}".encode()))
    taken = set()
    for i in order:
        if not links[i] & taken:
            taken.add(i)
    require(
        all((i in taken) == (not (taken & v)) for i, v in enumerate(links)),
        "nonmaximal or overlapping",
    )
    return tuple(sorted(taken))


def enumerate_sets():
    links = graph()
    return [select(links, draw) for draw in range(DRAWS)]


def range_(values):
    return [round(f(values), 4) for f in (min, median, max)]


def contrast(sets, mode, reference):
    rows = []
    for selected in sets:
        current, base = selected[mode], selected[reference]
        require(
            current["R"] == base["R"]
            and current["A"] == base["A"]
            and min(current["R"], current["A"]) > 0,
            "unmatched subset",
        )
        dr = base["miss"] - current["miss"]
        da = current["false"] - base["false"]
        actor, implicit = [base["types"][k][0] - current["types"][k][0] for k in ("主体", "暗因")]
        rows.append(
            dict(
                less_missed=dr > 0,
                budget=da * 100 <= current["A"] * 2,
                better_total=dr > da,
                actor=actor > 0,
                implicit=implicit > 0,
                both_targets=actor > 0 and implicit > 0,
                targets=actor + implicit > 0 and min(actor, implicit) >= 0,
                miss_pts=dr * 100 / current["R"],
                wrong_pts=da * 100 / current["A"],
            )
        )
    return dict(
        miss=range_([r["miss_pts"] for r in rows]),
        extra=range_([r["wrong_pts"] for r in rows]),
        counted={k: sum(r[k] for r in rows) for k in rows[0] if type(rows[0][k]) is bool},
        joint=sum(
            all(r[k] for k in ("less_missed", "budget", "targets", "better_total")) for r in rows
        ),
    )


def calculate():
    records = ledger.load_results()[0]
    choices = enumerate_sets()
    n = len(graph())
    by_index = [[] for _ in range(n)]
    for reply in records:
        by_index[reply["record"]["key"]].extend(reply["statements"])
    methods = (*gate.ARMS, *gate.BASES, "uniform", "uniform_high")
    results = []
    for chosen in choices:
        rows = [r for k in chosen for r in by_index[k]]
        results.append({mode: stats(rows, mode) for mode in methods})
    return dict(
        graph=sha(GRAPH.read_bytes()),
        study=sha(round_report.OUT.read_bytes()),
        draws=len(choices),
        unique=len(set(choices)),
        sizes=range_(list(map(len, choices))),
        coverage=range_([sum(i in subset for subset in choices) for i in range(n)]),
        risks=range_([r["previous"]["R"] for r in results]),
        supported=range_([r["previous"]["A"] for r in results]),
        comparisons={
            m: {k: contrast(results, m, k) for k in (*gate.BASES, "uniform", "uniform_high")}
            for m in gate.ARMS
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--register", action="store_true")
    group.add_argument("--write", action="store_true")
    q = p.parse_args()
    if q.register:
        save(GRAPH, capture())
        parts = enumerate_sets()
        print(
            "metadata only",
            len(set(parts)),
            range_(list(map(len, parts))),
            Counter(map(len, graph())),
        )
    else:
        result = calculate()
        if q.write:
            save(OUT, result)
        require(result == load(OUT), "changed conflict graph sensitivity")
        print(result["sizes"], result["comparisons"][gate.ARMS[0]])
