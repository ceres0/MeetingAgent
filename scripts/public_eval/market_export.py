"""Export bounded, content-free model columns and recount panel exclusions."""

import argparse
import json

import numpy as np

from meeting_agent.studio import market_review as policy
from scripts.public_eval.market_fit import HOME, PUBLIC, ROOT, counts, old_data, vector

FILE = ROOT / "src/meeting_agent/studio/market_weights.py"


def source(models):
    names = sorted(set().union(*(m.keys() for m in models)))
    data = "\n".join(f'    "{k}": {tuple(m.get(k, 0.0) for m in models)},' for k in names)
    return (
        '"""Per-feature columns for the committee, exported by market_export."""\n\n'
        "THRESHOLD = 0.0\n# fmt: off\nCOLUMNS = {\n" + data + "\n}\n# fmt: on\n"
        'COEFFICIENTS = [{k: vs[i] for k, vs in COLUMNS.items()} for i in range(len(COLUMNS["bias"]))]\n'
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    models = json.loads((HOME / "committee.json").read_bytes())
    if p.parse_args().write:
        FILE.write_text(source(models))
        return
    if source(models) != FILE.read_text():
        raise ValueError("different deployed coefficients")
    rows = list(old_data())
    data = [vector(r) for r in rows]
    arr = np.load(HOME / "exclusion.npz")
    y = np.array([r["label"] for r in rows])
    g = np.array([r["batch"] for r in rows])
    z = np.array([policy.scores(d) for d in data])
    ok = arr["present"]
    if not np.allclose(z[ok], arr["fit"][ok], atol=5e-5):
        raise ValueError("score export drift")
    chosen = np.array([policy.choose(r["source"], r["claim"]).action == "withhold" for r in rows])
    proof = np.array(["anchored" in d or "conflict" in d for d in data])
    out = {"dimensions": len(set().union(*(d.keys() for d in models))), "n": len(rows)}
    for label, values in [("held", arr["oof"]), ("fitted", z)]:
        mark = proof & (values.mean(1) >= policy.THRESHOLD)
        if label == "fitted" and not np.array_equal(chosen, mark):
            raise ValueError("policy differs from selected candidate")
        out[label] = {
            "all": counts(mark, y),
            "groups": {k: counts(mark & (g == k), y) for k in sorted(set(g))},
            "without_confirmation": counts(ok & (values.mean(1) >= policy.THRESHOLD), y),
            "without_score": counts(proof, y),
            "unanimous": counts(proof & (values.min(1) >= policy.THRESHOLD), y),
        }
        print(
            label,
            out[label]["all"],
            out[label]["without_confirmation"],
            out[label]["without_score"],
            out[label]["unanimous"],
        )
    path = PUBLIC / "market-calibration.json"
    if path.exists() and out != json.loads(path.read_text()):
        raise ValueError("changed summary")
    path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
