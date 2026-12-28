"""Compare actually executed local judge passes with the frozen CPU policy.

Only historic replies and the transfer group are used here. Cost of a
selective route is not inferred by multiplying a median by a smaller count.
"""

import json
from collections import Counter

from scripts.public_eval.enterprise_linear import eligible
from scripts.public_eval.enterprise_neural import DATA, OUT, scores


def count(group, votes):
    selected = Counter(r["label"] for r in group if votes[r["id"]] > 0)
    return [selected[label] for label in "RAU"]


def summary(stage):
    rows = [r for r in json.loads((DATA / f"{stage}-rows.json").read_bytes()) if eligible(r)]
    paired = json.loads((DATA / f"{stage}-1.46.0-pairs.json").read_bytes())
    fixed = {r["id"]: int(r["after"] != "pass") for r in paired}
    modes = {"cpu": {"probes": 0, "token_positions": 0}}
    groups = {"all": rows}
    if stage == "archive":
        groups["issuer"] = [r for r in rows if r["domain"] == "issuer"]
        groups["retest"] = [r for r in rows if r["stage"] == "retest"]
        groups["six"] = [r for r in groups["issuer"] if r["stage"] == "retest"]
    modes["cpu"]["added"] = {k: count(group, fixed) for k, group in groups.items()}
    for model in ["small", "large"]:
        for method in ["judge", "focus"]:
            tag = method + "-" + model
            files = (
                [tag + "-issuer", tag + "-rest"]
                if model == "large" and stage == "archive"
                else [tag]
            )
            votes, _, times = scores(stage, files, include_states=False)
            if set(votes) != {r["id"] for r in rows}:
                raise ValueError("incomplete judge passes")
            modes[tag] = {
                "probes": sum(t["probes"] for t in times.values()),
                "raw_tokens": sum(t["raw_tokens"] for t in times.values()),
                "token_positions": sum(t["with_shared_prefix"] for t in times.values()),
                "elapsed_ms": round(sum(t["ms"] for t in times.values()), 2),
                "added": {k: count(group, votes) for k, group in groups.items()},
                "increment_over_cpu": {
                    k: count([r for r in group if not fixed[r["id"]]], votes)
                    for k, group in groups.items()
                },
            }
    return modes


if __name__ == "__main__":
    result = {k: summary(k) for k in ("archive", "bridge")}
    f = OUT.with_name("enterprise-costs.json")
    if f.exists() and json.loads(f.read_text()) != result:
        raise ValueError("changed evidence")
    f.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    for k, table in result.items():
        for name, m in table.items():
            print(
                k,
                name,
                m["added"],
                m.get("increment_over_cpu", {}).get("all"),
                m.get("elapsed_ms", 0),
            )
