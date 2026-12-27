"""Fit a small interpretable detector. Never load the migration or acceptance sets."""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent.studio.qualifiers import features
from scripts.public_eval.enterprise_compare import GRID, PUBLIC, experiment, prepare
from scripts.public_eval.enterprise_linear import eligible
from scripts.public_eval.enterprise_nli import DATA
from scripts.public_eval.enterprise_strength import values

CUTOFF = 1.0
MODELS = (
    ("wide", values, {}, 2),
    ("real", features, {"source": "real"}, 3),
    ("contrasts", features, {"source": "controls"}, 3),
    ("mix2", features, {}, 2),
    ("mix5", features, {}, 5),
    ("mix15", features, {}, 15),
)
SELECTED = "mix5"
ARTIFACT = PUBLIC / "enterprise-fit.json"
WEIGHTS = Path(__file__).resolve().parents[2] / "src/meeting_agent/studio/qualifier_weights.py"


def fit():
    raw = (DATA / "archive-rows.json").read_bytes()
    rows = [r for r in json.loads(raw) if eligible(r)]
    old = [i for i, r in enumerate(rows) if r["stage"] != "retest" and r["label"] in "AR"]
    result = {
        "input": hashlib.sha256(raw).hexdigest(),
        "thresholds": GRID,
        "selected": SELECTED,
        "threshold": CUTOFF,
        "calibration_labels": len(old),
        "models": {},
    }
    coeff = {}
    previous = None
    for name, extract, spec, s in MODELS:
        if extract != previous:
            for r in rows:
                r["f"] = extract(r["source"], r["claim"])
            design = prepare(rows, False, extract)
            previous = extract
        summary, coef, _ = experiment(rows, old, design, spec, strength=s)
        if name == SELECTED:
            coeff = coef
        result["models"][name] = summary
        print(name, [g["at"][GRID.index(CUTOFF)] for g in summary.values()], flush=True)
    if not coeff:
        raise ValueError("no selection")
    result["coefficient_count"] = len(coeff)
    weights = '"""Logistic decision margin fitted by scripts.public_eval.enterprise_fit."""\n\n'
    weights += "THRESHOLD = " + str(CUTOFF) + "\n"
    weights += "COEFFICIENTS = {\n"
    for term, v in sorted(coeff.items()):
        weights += f'    "{term}": {v},\n'
    weights += "}\n"
    result["weights"] = hashlib.sha256(weights.encode()).hexdigest()
    return {ARTIFACT: json.dumps(result, sort_keys=True, indent=2) + "\n", WEIGHTS: weights}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    for path, s in fit().items():
        if p.parse_args().write and not path.exists():
            path.write_text(s)
        if path.read_text() != s:
            raise ValueError("do not silently replace the frozen candidate")
