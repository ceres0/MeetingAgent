"""Select a bounded evidence threshold by five-fold, meeting-disjoint evaluation."""

import argparse
import math
import re
from collections import Counter

from meeting_agent.studio.joint_evidence import classify, direct, eligible
from scripts.public_eval.cross_train import DIRECTORY, fit
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.link_features import FEATURES
from scripts.public_eval.semantic_runner import save

RESULT = PUBLIC / "link-development.json"
OUT = DIRECTORY / "joint_weights.py"
DIGEST = "a8122a3ecfe633c681fbb21df044878bfa90a45849dc18d5c78747bb866c0a21"


def validate(rows):
    require(sha(canonical(rows)) == DIGEST, "wrong observations")
    for r in rows:
        require(
            set(r) == {"key", "set", "tag", "hint", "diagnosis", "original", "base", "flags"}
            and re.fullmatch("[0-9a-f]{8,64}", r["key"])
            and r["tag"] in ("A", "T", "C", "O", "S")
            and r["hint"] in ("link", "role", "speaker", "credit", "unresolved", "")
            and all(
                type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 1.000001
                for x in r["flags"].values()
            ),
            "invalid anonymous vector",
        )


def count(rows, kept):
    def summary(group):
        tally = Counter(r["tag"] for i, r in group if kept[i])
        return {
            "risk": sum(v for k, v in tally.items() if k != "A"),
            "false": tally["A"],
            "T": tally["T"],
            "C": tally["C"],
            "implicit": sum(kept[i] and r["diagnosis"] == "暗因" for i, r in group),
        }

    indexed = list(enumerate(rows))
    return {
        "all": summary(indexed),
        **{
            k: summary([(i, r) for i, r in indexed if r["set"] == k])
            for k in ("dev", "prior", "test", "cross")
        },
    }


def calibrate(rows):
    validate(rows)
    permitted = [r for r in rows if not r["base"]]
    groups = {k: i % 5 for i, k in enumerate(sorted({r["key"] for r in permitted}))}
    summary = {
        "records": len(rows),
        "allowed": len(permitted),
        "groups": len(groups),
        "clear": sum(r["tag"] == "A" for r in permitted),
        "vectors": DIGEST,
        "direct": count(permitted, [direct(r["flags"], r["hint"]) for r in permitted]),
        "eligibility_only": count(permitted, [eligible(r["flags"], r["hint"]) for r in permitted]),
        "all_probes": count(permitted, [bool(r["hint"]) for r in permitted]),
    }
    tests = []
    choices = []
    for scope, training in [("all", permitted), ("hint", [r for r in permitted if r["hint"]])]:
        for reg in (0.25, 1, 4):
            cv = [fit([r for r in training if groups[r["key"]] != i], reg) for i in range(5)]
            final = fit(training, reg)
            for k in (5, 6, 7, 8, 9, 10, 11, 12, 14):
                t = k / 4
                held = count(
                    permitted,
                    [classify(r["flags"], r["hint"], cv[groups[r["key"]]], t) for r in permitted],
                )
                fitted = count(
                    permitted, [classify(r["flags"], r["hint"], final, t) for r in permitted]
                )
                h, f = held["all"], fitted["all"]
                ok = h["false"] <= 1 and f["false"] == 0
                entry = {
                    "scope": scope,
                    "penalty": reg,
                    "threshold": t,
                    "valid": ok,
                    "held": h,
                    "fitted": f,
                }
                tests.append(entry)
                if ok:
                    target = (
                        h["T"] + h["C"],
                        h["implicit"],
                        h["C"],
                        -h["false"],
                        h["risk"],
                        t,
                        reg,
                        scope,
                    )
                    choices.append((target, entry, held, fitted, final))
    require(bool(choices), "no conservative threshold")
    _, entry, held, fitted, coeff = max(choices, key=lambda v: v[0])
    summary.update(valid=len(choices), trials=tests, selected=entry, held=held, fitted=fitted)
    return summary, coeff


def publish():
    from scripts.public_eval.link_features import extract

    rows = extract()
    validate(rows)
    if FEATURES.exists():
        require(rows == load(FEATURES), "changed data")
    else:
        with FEATURES.open("xb") as f:
            f.write(b"[\n" + b",\n".join(canonical(r) for r in rows) + b"\n]\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--extract", action="store_true")
    p.add_argument("--fit", action="store_true")
    a = p.parse_args()
    if a.extract:
        publish()
    results, weights = calibrate(load(FEATURES))
    threshold = results["selected"]["threshold"]
    if a.fit:
        save(RESULT, results)
        if not OUT.exists():
            with OUT.open("x") as f:
                f.write(
                    '"""Fitted from prior numerical contrasts. No meeting text or actor IDs."""\n\n'
                )
                f.write(f"THRESHOLD = {threshold}\nCOEFFICIENTS = {{\n")
                for key, value in weights.items():
                    f.write(f'    "{key}": {value},\n')
                f.write("}\n")
    from meeting_agent.studio.joint_weights import COEFFICIENTS, THRESHOLD

    require(
        THRESHOLD == threshold
        and COEFFICIENTS.keys() == weights.keys()
        and all(
            math.isclose(v, COEFFICIENTS[k], rel_tol=1e-5, abs_tol=2e-6) for k, v in weights.items()
        ),
        "refit changes the parameters",
    )
    require(load(RESULT) == results, "changed grouped comparison")
    print(results["selected"], results["held"])


if __name__ == "__main__":
    main()
