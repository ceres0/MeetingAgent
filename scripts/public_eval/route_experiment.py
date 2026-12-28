"""Cross-fit evidence selection on older document clusters; score held-out effects later."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict

from meeting_agent.studio.route_checks import investigate
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.route_development import DATA, count, groups


# Uncertain readings never count as a successful action. Collapse paired
# generations so a second reading of the same evidence cannot inflate support.
def collapse(rows):
    documents = defaultdict(set)
    for r in rows:
        for channel in r["proofs"]:
            documents[(channel, r["key"])].add(r["label"])
    table = defaultdict(Counter)
    for (channel, _), labels in documents.items():
        result = "A" if "A" in labels else "U" if "U" in labels else "R"
        table[channel][result] += 1
    return {k: dict(v) for k, v in table.items()}


def estimate(table):
    # Mean of a Beta(1,2) prior after one conservative observation per
    # document. A ranking statistic for abstention, not calibrated confidence.
    return {k: round((v.get("R", 0) + 1) / (sum(v.values()) + 3), 6) for k, v in table.items()}


def train(rows):
    return estimate(collapse(rows))


def review(rows):
    g = groups(rows)
    for r in rows:
        proofs, (issue, _), tried = (
            investigate(r["source"], r["claim"])
            if r["before"] == "pass"
            else ([], (None, None), [])
        )
        if bool(issue) != r["warn"]:
            raise ValueError("different 1.47 eligibility")
        r["proofs"] = sorted({p.family for p in proofs})
        r["tools"] = tried
        r["fold"] = int(hashlib.sha256(("route-fold-01" + r["key"]).encode()).hexdigest(), 16) % 5
    weights = train(rows)
    splits = {i: train(r for r in rows if r["fold"] != i) for i in range(5)}
    cross = {
        k: train(r for r in rows if r["batch"] != k)
        for k in ("archive", "bridge", "sealed", "long")
    }
    for r in rows:
        for mode, policy in (
            ("fitted", weights),
            ("folds", splits[r["fold"]]),
            ("transfer", cross[r["batch"]]),
        ):
            r[mode] = max([policy.get(k, 0.0) for k in r["proofs"]] + [0.0])
    channels = sorted(weights)

    def data(subset):
        return {
            "A": sum(r["label"] == "A" for r in subset),
            "channels": {k: count(subset, lambda r, key=k: key in r["proofs"]) for k in channels},
            "confirmed": count(subset, lambda r: bool(r["proofs"])),
            "additional": count(subset, lambda r: bool(r["proofs"]) and not r["warn"]),
            "remaining": count(subset, lambda r: r["warn"] and not r["proofs"]),
            "trials": {
                mode: {
                    str(cut): count(subset, lambda r, t=cut, k=mode: r[k] >= t)
                    for cut in (0.4, 0.5, 0.55, 0.6, 0.7, 0.8, 0.9)
                }
                for mode in ("fitted", "folds", "transfer")
            },
        }

    return {
        "data": sha(DATA.read_bytes()),
        "classes": ["R", "A", "U"],
        "weights": weights,
        "documents": collapse(rows),
        "groups": {name: data(part) for name, part in g.items()},
    }


def run(name):
    data = load(DATA)
    report = review(data)
    print(report["documents"], report["weights"])
    for batch, stats in report["groups"].items():
        print(
            batch,
            stats["confirmed"],
            stats["additional"],
            stats["trials"]["folds"]["0.5"],
            stats["trials"]["transfer"]["0.5"],
        )
    if name:
        path = PUBLIC / f"route-{name}.json"
        if path.exists() and load(path) != report:
            raise ValueError("keep the previous experiment")
        path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--save", choices=["initial", "expanded", "policy", "calibration"])
    run(p.parse_args().save)
