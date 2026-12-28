"""Re-estimate channel reliability after the two registered failures."""

import argparse
import json

from meeting_agent.studio.automatic_review import MINIMUM, find_all
from scripts.public_eval import transfer_fit as old
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.route_experiment import collapse, estimate
from scripts.public_eval.transfer_inputs import HOME


def fit():
    rows = old.examples()
    f = HOME / "test-baseline.json"
    for r in load(f):
        r.update(batch="second", before=r["normal"][0], proofs=[])
        if r["before"] == "pass":
            found, _, _ = find_all(r["source"], r["claim"])
            r["proofs"] = sorted({v.family for v in found})
        rows.append(r)
    table = collapse(rows)
    weights = estimate(table)
    groups = {}
    for name in sorted({v["batch"] for v in rows}):
        part = [r for r in rows if r["batch"] == name]
        x = estimate(collapse(r for r in rows if r["batch"] != name))
        groups[name] = {"fit": old.stats(part, weights), "transfer": old.stats(part, x)}
    return {
        "weights": weights,
        "documents": table,
        "groups": groups,
        "second": sha(f.read_bytes()),
        "threshold": MINIMUM,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--save", action="store_true")
    data = fit()
    print(data)
    if p.parse_args().save:
        filename = PUBLIC / "confirm-fit.json"
        if filename.exists() and load(filename) != data:
            raise ValueError("preserve result")
        filename.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
