"""Refit the low-cost ranker from anonymous numerical measurements, offline."""

import argparse
from collections import Counter

from meeting_agent.studio import clause_policy as policy
from meeting_agent.studio import clause_trace
from scripts.public_eval import clause_history as history
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "clause-training.json"
RESULT = PUBLIC / "clause-fit.json"
SOURCE = ROOT / "src/meeting_agent/studio/clause_weights.py"
REG = (0.125, 0.5, 1.0, 2.0, 4.0)
CUTS = (1.50, 1.625, 1.75, 1.875, 2.0, 2.125, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5, 4.0)
PAST = history.PAST


def extract():
    examples = list(history.study())
    shape = []
    cohort = Counter()
    for r in examples:
        for i, turns, refs, text, (label, detail, _, other) in r.statements():
            if r.previous[i] == 1 or label == "U":
                continue
            fields, lead = clause_trace.inspect(turns, refs, text)
            cohort[r.panel] += 1
            if lead:
                shape.append([r.panel, int(r.key), label, detail, other, lead.key, fields])
    stamp = sha(canonical([v.description() for v in examples]))
    require(
        stamp == "8dbbf909525a0458c57f9dacc2a60497987fd34fdfd771618fdc7442062c8952",
        "historical data changed",
    )
    return {"source": stamp, "records": shape, "available": dict(cohort)}


def logit(x, y, w, l2):
    import numpy as np

    beta = np.zeros(x.shape[1])
    reg = np.eye(len(beta)) * l2
    reg[0, 0] = 1e-6
    for _ in range(30):
        p = 1 / (1 + np.exp(-(x @ beta)))
        gradient = w * p * (1 - p)
        step = np.linalg.solve((x.T * gradient) @ x + reg, x.T @ (w * (y - p)) - reg @ beta)
        beta += step
        if abs(step).max() < 1e-8:
            break
    return beta


def summary(data, actions):
    taken = [r for r, ok in zip(data, actions, strict=True) if ok]
    return {
        "risk": sum(r[2] not in "AP" for r in taken),
        "supported": sum(r[2] in "AP" for r in taken),
        "implicit": sum(r[3] == "暗因" for r in taken),
        "owners": sum(r[2] == "T" for r in taken),
        "causal": sum(r[2] == "C" for r in taken),
        "by_panel": {
            name: [
                sum(r[0] == name and r[2] not in "AP" for r in taken),
                sum(r[0] == name and r[2] in "AP" for r in taken),
            ]
            for name in PAST
        },
    }


def fit(data):
    import numpy as np

    require(
        set(row[0] for row in data) == set(PAST)
        and all(
            1 <= r[1] <= 565
            and r[2] in "APTCSO"
            and r[4] in ("A", "R", "U")
            and all(0 < value <= 1 for value in r[-1].values())
            for r in data
        ),
        "unexpected feature record",
    )
    columns = sorted({key for r in data for key in r[-1]})
    x = np.array([[1.0, *[r[-1].get(k, 0.0) for k in columns]] for r in data], dtype=float)
    y = np.array([r[2] not in "AP" for r in data], dtype=float)
    # Disagreement can down-weight a noisy example. No secondary vote is
    # available to, or used by, the running product.
    reliability = np.array([1.0 if r[4] == ("A" if r[2] in "AP" else "R") else 0.75 for r in data])
    panels = np.array([r[0] for r in data])
    groups = np.array([r[1] % 5 for r in data])

    def bank(test, regularization):
        values = logit(x[~test], y[~test], reliability[~test], regularization)
        return {
            k: float(round(float(v), 6)) for k, v in zip(["offset", *columns], values, strict=True)
        }

    simple = np.array([policy.direct(k, f) for *_, k, f in data])
    allowed = np.array([policy.evidence(k, f) for *_, k, f in data])
    solutions = []
    counts = []
    for reg in REG:

        def model(index=None, reg=reg):
            return [bank((panels == key) | (groups == index), reg) for key in PAST]

        banks = model()
        held = [model(i) for i in range(5)]
        full, cv, transfer = [], [], []
        for entry in data:
            name, group, *_, fields = entry
            full.append(policy.margin(fields, banks))
            cv.append(policy.margin(fields, held[group % 5]))
            transfer.append(policy.predict(fields, banks[PAST.index(name)]))
        for cut in CUTS:
            score = []
            for margins in (full, cv, transfer):
                score.append(summary(data, simple | ((np.array(margins) >= cut) & allowed)))
            fitted, grouped, unseen = score
            safe = bool(
                fitted["supported"] == 0
                and grouped["supported"] <= 5
                and unseen["supported"] <= 6
                and max(s[1] for s in grouped["by_panel"].values()) <= 2
            )
            counts.append(
                [
                    reg,
                    cut,
                    safe,
                    *[
                        [v[k] for k in ("risk", "supported", "owners", "causal", "implicit")]
                        for v in score
                    ],
                ]
            )
            if safe:
                key = (
                    grouped["owners"] + grouped["causal"] - 2 * grouped["supported"],
                    grouped["implicit"],
                    grouped["risk"] - 3 * grouped["supported"],
                    -unseen["supported"],
                    cut,
                    reg,
                )
                solutions.append(
                    (
                        key,
                        banks,
                        dict(fit=fitted, grouped=grouped, excluded_panel=unseen, l2=reg, cut=cut),
                    )
                )
    require(solutions, "no eligible development setting")
    _, banks, selected = max(solutions, key=lambda x: x[0])
    return banks, {
        "input": sha(DATA.read_bytes()),
        "n": len(data),
        "columns": len(columns),
        "direct": summary(data, simple),
        "eligible": summary(data, allowed | simple),
        "sweep": counts,
        "selected": selected,
        "bank": sha(canonical(banks)),
    }


def source(banks, cut):
    return (
        '"""Generated offline by scripts.public_eval.clause_fit. No meeting text or user identifiers."""\n\n'
        + f"CUT = {cut!r}\nBANKS = (\n"
        + "".join(
            "    {\n" + "".join(f'        "{k}": {v!r},\n' for k, v in row.items()) + "    },\n"
            for row in banks
        )
        + ")\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--features", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    if a.features:
        save(DATA, extract())
    banks, result = fit(load(DATA)["records"])
    code = source(banks, result["selected"]["cut"])
    if a.record:
        save(RESULT, result)
        if not SOURCE.exists():
            SOURCE.write_text(code)
    require(
        SOURCE.read_text() == code and result == load(RESULT),
        "different fitted weights or calibration",
    )
    print("fitted", result["n"], result["columns"], "selected", result["selected"])
