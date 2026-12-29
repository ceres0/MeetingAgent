"""Check each of seven closed studies against both historical defaults."""

import argparse
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import anchor_regression as older
from scripts.public_eval import balance_features as features
from scripts.public_eval import balance_history as history
from scripts.public_eval.clause_regression import scope, summary
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "balance-history.json"
OUT = PUBLIC / "balance-regression.json"
RELEASE = PUBLIC / "balance-regression-release.json"
ARMS = ("adaptive", "prudent", "precise")
PANELS = (*history.PAST, *(k + "_single" for k in history.PAST[3:]))


def catalog():
    records = history.study()
    docs = [r.description() for r in records]
    require(
        len(docs) == 2022 and sha(canonical(docs)) == features.HISTORY,
        "wrong labels or historical scope",
    )
    return records, docs


def replay(items, name):
    with patch.object(clause_policy, "GUARD", name):
        values = [scope(r) for r in items]
    print(name, len(values), "historical positions", flush=True)
    return values


def capture():
    require(
        __version__ == "1.71.0" and clause_policy.GUARD == ARMS[0] and not clause_policy.RECOVER,
        "wrong candidate",
    )
    records, docs = catalog()
    runs = {name: replay(records, name) for name in ("off", *ARMS)}
    save(DATA, dict(input=features.HISTORY, documents=docs, runs=runs))


def check_group(rows, mode):
    a, b, c = [summary(rows, k) for k in ("original", "previous", mode)]
    return older.gate(c, b, a)


def flow(rows, mode):
    stats = {
        "lost_risk": 0,
        "lost_good": 0,
        "restored_risk": 0,
        "restored_good": 0,
        "changed_unknown": 0,
    }
    for r in rows:
        for label, b, c in zip(r["observed"], r["previous"], r[mode], strict=True):
            if (b == 1) == (c == 1):
                continue
            if label[0] == "U":
                stats["changed_unknown"] += 1
            else:
                stats[
                    ("lost_" if c == 1 else "restored_") + ("good" if label[0] in "AP" else "risk")
                ] += 1
    return stats


def calculate():
    x = load(DATA)
    rows = x["documents"]
    runs = x["runs"]
    require(
        len(rows) == 2022
        and x["input"] == features.HISTORY == sha(canonical(rows))
        and set(runs) == {"off", *ARMS}
        and all(len(v) == len(rows) for v in runs.values()),
        "missing history",
    )
    for i, row in enumerate(rows):
        state, codes = runs["off"][i]
        require(row["key"] == i and row["previous"] == codes, "disabled decisions changed")
        for mode in ARMS:
            current, actions = runs[mode][i]
            require(
                current == state
                and len(actions) == len(codes) == len(row["observed"])
                and (state == "ok" or all(c == 1 for c in actions)),
                "status or ordering changed",
            )
            row[mode] = actions
        for a, b, c in zip(*(row[m] for m in ARMS), strict=True):
            require((a == 1 or b != 1) and (b == 1 or c != 1), "nonmonotone choice")
    metrics = {}
    gates = {m: {} for m in ARMS}
    for cohort in PANELS:
        group, _, filter_ = cohort.partition("_")
        part = [r for r in rows if r["panel"] == group and (not filter_ or len(r["observed"]) == 1)]
        metrics[cohort] = {k: summary(part, k) for k in ("original", "previous", *ARMS)}
        for m in ARMS:
            gates[m][cohort] = check_group(part, m)
    return dict(
        ledger=sha(DATA.read_bytes()),
        scores=metrics,
        gate=gates,
        changes={m: flow(rows, m) for m in ARMS},
    )


def deliver(selected):
    require(
        selected in (*ARMS, "previous") and __version__ == "1.72.0" and not clause_policy.RECOVER,
        "wrong delivery",
    )
    name = selected if selected != "previous" else "off"
    require(clause_policy.GUARD == name, "unregistered default")
    records, docs = catalog()
    original = load(DATA)
    actions = [scope(r) for r in records]
    require(
        docs == original["documents"] and actions == original["runs"][name],
        "actual release disagrees",
    )
    save(
        RELEASE,
        dict(
            historical=len(actions),
            selected=selected,
            decisions=sha(canonical(actions)),
            manifest=sha(OUT.read_bytes()),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--shipping", choices=(*ARMS, "previous"))
    a = p.parse_args()
    if a.capture:
        capture()
    result = calculate()
    if a.capture:
        save(OUT, result)
    require(load(OUT) == result, "changed metrics")
    if a.shipping:
        deliver(a.shipping)
    for k, v in result["gate"].items():
        print(k, result["changes"][k], [g for g, d in v.items() if not all(d.values())])
