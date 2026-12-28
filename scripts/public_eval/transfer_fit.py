"""Fit reliability on the first five historical cohorts, with grouped validation."""

import argparse
import json
from collections import Counter

from meeting_agent.studio.automatic_review import MINIMUM, find_all
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.route_development import DATA
from scripts.public_eval.route_experiment import collapse, estimate
from scripts.public_eval.route_web import HOME


def examples():
    rows = load(DATA)
    for r in load(HOME / "test-baseline.json"):
        r.update(batch="first", before=r["normal"][0])
        rows.append(r)
    for r in rows:
        r["proofs"] = []
        if r["before"] == "pass":
            proofs, _, _ = find_all(r["source"], r["claim"])
            r["proofs"] = sorted({v.family for v in proofs})
    return rows


def stats(rows, weights):
    tally = Counter(
        r["label"] for r in rows if any(weights.get(t, 0) >= MINIMUM for t in r["proofs"])
    )
    return [tally[k] for k in "RAU"]


def evaluate():
    rows = examples()
    full = collapse(rows)
    weights = estimate(full)
    groups = {}
    for group in sorted({r["batch"] for r in rows}):
        selected = [r for r in rows if r["batch"] == group]
        cross = estimate(collapse(r for r in rows if r["batch"] != group))
        groups[group] = {"fit": stats(selected, weights), "transfer": stats(selected, cross)}
    return {
        "weights": weights,
        "documents": full,
        "groups": groups,
        "history": sha(DATA.read_bytes()),
        "prior": sha((HOME / "test-baseline.json").read_bytes()),
        "threshold": MINIMUM,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--save", action="store_true")
    args = p.parse_args()
    evidence = evaluate()
    print(evidence["documents"], evidence["weights"], evidence["groups"])
    if args.save:
        dest = PUBLIC / "transfer-fit.json"
        if dest.exists() and load(dest) != evidence:
            raise ValueError("preserve earlier estimate")
        dest.write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n")
