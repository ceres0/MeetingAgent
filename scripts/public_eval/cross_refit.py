"""Re-fit the fixed local scorer offline using only numeric observations from past panels."""

import argparse
import json
import math
import re

from meeting_agent.studio.exchange_check import DETAILS
from meeting_agent.studio.path_weights import COEFFICIENTS, THRESHOLD
from scripts.public_eval import cross_train as training
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

DATA = PUBLIC / "cross-features.json"


def validate(rows):
    base = load(training.RESULT)
    require(sha(canonical(rows)) == base["inputs"], "use only the preregistered previous sources")
    for r in rows:
        require(
            set(r) == {"key", "tag", "flags", "le", "base", "proposal", "primary"},
            "unexpected content field",
        )
        require(
            re.fullmatch("[0-9a-f]{64}", r["key"])
            and r["tag"] in ("A", "C", "S", "T", "O")
            and (r["le"] is None or r["le"] in DETAILS),
            "non-anonymous tuple",
        )
        require(
            all(type(r[k]) is bool for k in ("base", "proposal", "primary")), "expected action bit"
        )
        require(
            set(r["flags"]) <= COEFFICIENTS.keys() - {"constant"}
            and all(
                type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 1.000001
                for x in r["flags"].values()
            ),
            "unexpected feature",
        )
    return base


def publish():
    rows = list(training.candidates())
    validate(rows)
    if DATA.is_file():
        require(load(DATA) == rows, "changed observations")
        return
    with DATA.open("x", encoding="ascii") as file:
        file.write(
            "[\n"
            + ",\n".join(
                json.dumps(r, sort_keys=True, separators=(",", ":"), allow_nan=False) for r in rows
            )
            + "\n]\n"
        )


def check():
    rows = load(DATA)
    original = validate(rows)
    fitted, actual = training.calibrate(rows)
    require(
        actual == {k: v for k, v in original.items() if k != "weights"},
        "different held-out selection",
    )
    require(
        fitted.keys() == COEFFICIENTS.keys() and actual["selected"]["threshold"] == THRESHOLD,
        "different feature catalogue",
    )
    require(sha(training.DEST.read_bytes()) == original["weights"], "shipped scorer changed")
    # Small BLAS differences across architectures can change the last digit of
    # a weight rounded to seven places; action and fold counts above are exact.
    error = max(abs(fitted[k] - v) for k, v in COEFFICIENTS.items())
    require(error <= 1.01e-7, "material weight change")
    print(
        len(rows),
        "observations",
        actual["training_groups"],
        "training groups",
        len(actual["trials"]),
        "settings, largest absolute difference",
        error,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", action="store_true")
    if p.parse_args().export:
        publish()
    check()
