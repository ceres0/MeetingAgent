"""Compare localized decisions under batch holdout and the shipped six-place export."""

import json
from collections import Counter

import numpy as np

from meeting_agent.studio.claim_edges import bind
from meeting_agent.studio.semantic_policy import WEIGHTS, margin, priority, withdraw
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.semantic_judge import HOME, eligible
from scripts.public_eval.semantic_runner import save


def main():
    data = HOME / "prior.json"
    rows = [r for r in load(data) if eligible(r)]
    if load(HOME / "paired.json") != WEIGHTS:
        raise ValueError("coefficient mismatch")
    z = np.load(HOME / "paired-oof.npy")
    report = {"input": sha(data.read_bytes()), "batches": {}}
    for group in ["all", *sorted({r["batch"] for r in rows})]:
        counter = Counter()
        for row, v in zip(rows, z, strict=True):
            if group != "all" and row["batch"] != group:
                continue
            s, t = row["source"], row["claim"]
            label = row["label"]
            counter["eligible_" + label] += 1
            edges = list(bind(s, t))
            if not edges:
                continue
            edge, _ = max(edges, key=lambda e: (priority(e[0]), e[0].evidence))
            counter["all_" + label] += 1
            if withdraw(edge, v):
                counter["holdout_" + label] += 1
            if withdraw(edge, margin(s, t, edges)):
                counter["final_" + label] += 1
        report["batches"][group] = dict(counter)
    save(PUBLIC / "semantic-calibration.json", report)
    print(json.dumps(report["batches"]["all"]))


if __name__ == "__main__":
    main()
