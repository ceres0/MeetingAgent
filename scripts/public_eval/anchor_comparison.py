"""Matched-capacity withdrawals and paired intervals under two clustering assumptions."""

import argparse
from collections import defaultdict
from random import Random
from unittest.mock import patch

from scripts.public_eval import anchor_gate as gate
from scripts.public_eval import anchor_ledger as ledger
from scripts.public_eval import anchor_report
from scripts.public_eval import clause_capacity as capacity
from scripts.public_eval.blind_report import DRAWS
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "anchor-comparison.json"


def count(r, key):
    visible = int(r[key] == "pass")
    error = (1 - visible) if r["label"] == "A" else visible
    return int(error)


def interval(values):
    values.sort()
    if not values:
        return None
    return [round(values[len(values) // 40], 3), round(values[39 * len(values) // 40], 3)]


def contrast(replies, mode, ref, *, group="key"):
    """One original meeting is one resampling unit even if neither reply parses."""
    table = defaultdict(lambda: [0] * 10)
    for q in replies:
        # respective counts and net reductions: any risk, supported,
        # principal actor, implied causation, exposed requests.
        v = table[q["record"][group]]
        v[8] += 1
        rows = q["statements"]
        risk = [r for r in rows if r["label"] == "R"]
        v[9] += int(any(z[ref] == "pass" for z in risk)) - int(any(z[mode] == "pass" for z in risk))
        for r in rows:
            if r["label"] not in ("A", "R"):
                continue
            net = count(r, ref) - count(r, mode)
            offset = 2 if r["label"] == "A" else 0
            v[offset] += 1
            v[offset + 1] += net
            if r["detail"] in ("主体", "暗因"):
                i = 4 if r["detail"] == "主体" else 6
                v[i] += 1
                v[i + 1] += net
    # Each saved entry is a list of small integer counts. Preserve ties,
    # repeated-issuer correlation, and all-zero impressions in each draw.
    rows = list(table.values())
    require(rows, "empty trial")
    rng = Random(129201)
    keys = ("miss", "wrong", "actor", "implied", "requests", "errors", "focus")
    distributions = {k: [] for k in keys}
    for _ in range(DRAWS):
        columns = [sum(part) for part in zip(*rng.choices(rows, k=len(rows)), strict=True)]
        for i, k in enumerate(keys[:5]):
            den, x = columns[i * 2 : i * 2 + 2]
            if den:
                distributions[k].append(100 * x / den)
        for field, i in (("errors", 0), ("focus", 4)):
            n, a, m, b = columns[i : i + 4]
            if n + m:
                distributions[field].append(100 * (a + b) / (n + m))
    return {
        "groups": len(rows),
        "draws": DRAWS,
        **{k: {"interval": interval(v), "valid": len(v)} for k, v in distributions.items()},
    }


def evaluate(replies, chosen):
    rows = [r for q in replies for r in q["statements"]]
    comparison = {}
    for mode in dict.fromkeys((chosen, "aligned")):
        comparison[mode] = {}
        for key in (*gate.BASES, *gate.FIXED, "new_strict", "only_proofs"):
            if key == mode:
                continue
            comparison[mode][key] = {
                k: contrast(replies, mode, key, group=k) for k in ("key", "cluster")
            }
    # One common pool across the candidate and the two uniform policies,
    # including any actual extra withdrawals outside the new strict policy.
    modes = (*gate.ARMS, "uniform", "uniform_high")
    matched = {}
    with patch.object(capacity.clause_gate, "CANDIDATES", modes):
        shared = [r for r in rows if r["label"] in "AR" and r["label"] == r["other"]]
        for m in modes:
            matched[m] = dict(all=capacity.analysis(rows, m), both=capacity.analysis(shared, m))
    return dict(selected=chosen, intervals=comparison, capacity=matched)


def report():
    replies, _, _, _ = ledger.load_results()
    r = load(anchor_report.OUT)
    data = evaluate(replies, r["selected"])
    for mode, detail in data["capacity"].items():
        facts = detail["all"]
        require(
            r["scores"]["previous"]["miss"] - r["scores"][mode]["miss"]
            == facts["choice"]["R"] - facts["restored"]["R"]
            and r["scores"][mode]["false"] - r["scores"]["previous"]["false"]
            == facts["choice"]["A"] - facts["restored"]["A"],
            "different net actions",
        )
    return data | {"input": sha(anchor_report.OUT.read_bytes())}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = report()
    if args.write:
        save(OUT, data)
    require(load(OUT) == data, "unmatched counterfactual")
    for k, t in data["capacity"].items():
        print(k, {i: v for i, v in t["all"].items() if i != "strata"})
