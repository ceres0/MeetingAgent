"""Fit a small ridge-logistic score on prior studies only. No text features or issuer IDs."""

import argparse
from collections import Counter
from pathlib import Path

from meeting_agent.studio import exchange_check, path_review
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import GRADE, HOME, panel
from scripts.public_eval.semantic_runner import save

DIRECTORY = Path(__file__).resolve().parents[2] / "src/meeting_agent/studio"
DEST = DIRECTORY / "path_weights.py"
RESULT = PUBLIC / "cross-development.json"
GRID = (0.5, 2.0, 6.0)
FOLDS = 5


def candidates():
    for stage in ("dev", "test"):
        record = load(GRADE if stage == "test" else HOME / "dev-readings.json")
        tags = "".join(record["labels"])
        baseline = load(HOME / f"{stage}-base-wire.json")["rows"]
        candidate = load(HOME / f"{stage}-proposal-wire.json")["rows"]
        ids, items = panel(stage)
        require(ids == record["generations"], "different old panel")
        for j, (source, answers) in enumerate(items):
            turns = [
                {"id": "t" + str(n), "speaker": s, "text": t}
                for n, (s, t) in enumerate(source[-1], 1)
            ]
            for i, (stream, _raw, state, refs, claim) in enumerate(answers):
                n = j * 4 + i
                for rows in baseline, candidate:
                    require(
                        rows[n]["id"] == source[0] + "-" + stream and rows[n]["status"] == state,
                        "unpaired label",
                    )
                tag = tags[n]
                if tag in ("X", "U"):
                    continue
                require(state == "ok", "missing first reply")
                stopped = baseline[n]["daily"]["decision"] in ("invalid", "stop")
                lead = None
                data = {}
                if not stopped:
                    citations = ["t" + str(k) for k in refs]
                    # Use the same four-turn neighborhood as the actual application.
                    turns_in_view = exchange_check.nearby(
                        turns, {t["id"]: a for a, t in enumerate(turns)}, citations
                    )
                    lead = exchange_check.choose(turns_in_view, citations, claim)
                    data, _ = path_review.evaluate(turns_in_view, citations, claim, lead)
                yield {
                    "key": source[2],
                    "tag": tag,
                    "flags": data,
                    "le": lead.kind if lead else None,
                    "base": stopped,
                    "proposal": candidate[n]["daily"]["decision"] in ("stop", "invalid"),
                    "primary": stage == "test" and stream.endswith("-prior"),
                }


def fit(values, penalty):
    # Newton's method, strictly ordered features and no GPU. No training
    # dependency is imported by Studio.
    import numpy as np

    keys = sorted({k for r in values for k in r["flags"]})
    x = np.array([[1] + [r["flags"].get(n, 0) for n in keys] for r in values], dtype=np.float64)
    y = np.array([int(r["tag"] != "A") for r in values])
    beta = np.zeros(len(keys) + 1)
    reg = np.diag([0] + [penalty] * len(keys))
    for _ in range(40):
        p = 1 / (1 + np.exp(-(x @ beta)))
        hess = (x.T * (p * (1 - p))) @ x + reg
        delta = np.linalg.solve(hess, x.T @ (p - y) + reg @ beta)
        beta -= delta
        if np.linalg.norm(delta) < 1e-8:
            break
    else:
        raise ValueError("unstable model")
    return {n: round(float(v), 7) for n, v in zip(["constant", *keys], beta, strict=True)}


def evaluate(rows, pred):
    group = [r for r in rows if r["primary"]]
    result = {}
    for name, portion in [("panel", rows), ("prior", group)]:
        misses = Counter(r["tag"] for r in portion if not pred(r) and r["tag"] != "A")
        fp = sum(bool(pred(r)) for r in portion if r["tag"] == "A")
        result[name] = {
            "A": sum(r["tag"] == "A" for r in portion),
            "R": sum(r["tag"] != "A" for r in portion),
            "false": fp,
            "miss": sum(misses.values()),
            "T": misses["T"],
            "C": misses["C"],
        }
    return result


def gate(scores, ref):
    return all(100 * (v["false"] - ref[k]["false"]) <= v["A"] for k, v in scores.items())


def cv(rows, groups, regularity):
    train = [r for r in rows if not r["base"]]
    params = [fit([r for r in train if groups[r["key"]] != i], regularity) for i in range(FOLDS)]
    return {id(r): path_review.score(r["flags"], params[groups[r["key"]]]) for r in train}


def objective(score):
    m = score["panel"]
    return (m["T"] + m["C"], m["miss"] + m["false"], m["false"])


def calibrate(rows):
    groups = {k: j % FOLDS for j, k in enumerate(sorted({r["key"] for r in rows if not r["base"]}))}
    paths = path_review
    base = evaluate(rows, lambda r: r["base"])
    report = {
        "1.56": base,
        "1.58": evaluate(rows, lambda r: r["proposal"]),
        "all_exchange": evaluate(rows, lambda r: r["base"] or r["le"] is not None),
        "structure": evaluate(rows, lambda r: r["base"] or paths.certain(r["le"], r["flags"])),
        "trials": [],
        "folds": FOLDS,
        "training_groups": len(groups),
        "inputs": sha(canonical(rows)),
    }
    feasible = []
    for reg in GRID:
        scores = cv(rows, groups, reg)
        for i in range(4, 13):
            cutoff = i / 4

            def predict(r, table=scores, minimum=cutoff):
                if r["base"]:
                    return True
                kind, f = r["le"], r["flags"]
                return bool(
                    paths.certain(kind, f) or paths.need_score(kind, f) and table[id(r)] >= minimum
                )

            counts = evaluate(rows, predict)
            item = {"reg": reg, "threshold": cutoff, "counts": counts, "ok": gate(counts, base)}
            report["trials"].append(item)
            if item["ok"]:
                feasible.append((objective(counts), -cutoff, -reg, item))
    require(feasible, "no out-of-fold candidate")
    pick = min(feasible)[-1]
    weights = fit([r for r in rows if not r["base"]], pick["reg"])
    report["selected"] = pick
    report["refit"] = evaluate(
        rows,
        lambda r: (
            r["base"]
            or paths.certain(r["le"], r["flags"])
            or paths.need_score(r["le"], r["flags"])
            and paths.score(r["flags"], weights) >= pick["threshold"]
        ),
    )
    for mode in ("refit", "structure"):
        require(
            all(
                100 * (v["false"] - base[k]["false"]) <= 2 * v["A"] for k, v in report[mode].items()
            ),
            "old false-withdrawal regression",
        )
    return weights, report


def output(weights, threshold):
    return (
        '"""Fitted by scripts.public_eval.cross_train. No user content or identifiers."""\n\n'
        f"THRESHOLD = {threshold}\nCOEFFICIENTS = {{\n"
        + "".join(f'    "{k}": {v},\n' for k, v in weights.items())
        + "}\n"
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    rows = list(candidates())
    weights, report = calibrate(rows)
    text = output(weights, report["selected"]["threshold"])
    report["weights"] = sha(text.encode())
    if args.write:
        DEST.write_text(text)
        save(RESULT, report)
    require(text == DEST.read_text() and report == load(RESULT), "changed calibration")
    print({k: v for k, v in report.items() if k != "trials"})


if __name__ == "__main__":
    main()
