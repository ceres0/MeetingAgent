"""Matched-capacity withdrawals and paired intervals under two clustering assumptions."""

import argparse
from unittest.mock import patch

from scripts.public_eval import clause_capacity as capacity
from scripts.public_eval import round_gate as gate
from scripts.public_eval import round_ledger as ledger
from scripts.public_eval import round_report
from scripts.public_eval.anchor_comparison import contrast
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "round-comparison.json"


def evaluate(replies, chosen):
    rows = [r for q in replies for r in q["statements"]]
    comparison = {}
    for mode in dict.fromkeys((chosen, "responsive", "cautious", "restricted")):
        comparison[mode] = {}
        for key in (*gate.BASES, *gate.FIXED, "new_strict", "recover_only"):
            if key == mode:
                continue
            comparison[mode][key] = {
                k: contrast(replies, mode, key, group=k) for k in ("key", "cluster")
            }
    # One common pool across the candidate and the two uniform policies,
    # including any actual extra withdrawals outside the new strict policy.
    modes = (*gate.ARMS, "uniform", "uniform_high", "recover_only")
    matched = {}
    with patch.object(capacity.clause_gate, "CANDIDATES", modes):
        shared = [r for r in rows if r["label"] in "AR" and r["label"] == r["other"]]
        for m in modes:
            matched[m] = dict(all=capacity.analysis(rows, m), both=capacity.analysis(shared, m))
    return dict(selected=chosen, intervals=comparison, capacity=matched)


def report():
    replies, _, _, _ = ledger.load_results()
    r = load(round_report.OUT)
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
    return data | {"input": sha(round_report.OUT.read_bytes())}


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
