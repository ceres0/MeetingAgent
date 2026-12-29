"""Verify the six historical panels using original request boundaries, including refusals."""

import argparse
from collections import Counter
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import anchor_history as history
from scripts.public_eval.anchor_features import HISTORY
from scripts.public_eval.clause_regression import scope, summary, within
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "anchor-history.json"
RESULT = PUBLIC / "anchor-regression.json"
RELEASE = PUBLIC / "anchor-regression-release.json"
ARMS = ("aligned", "guarded", "only_proofs")
PANELS = (*history.PAST, "fourth_single", "fifth_single", "sixth_single")
MODES = ("original", "previous", *ARMS)


def records(name):
    rows = history.study()
    with patch.object(clause_policy, "GUARD", name):
        outcomes = [scope(r) for r in rows]
    print(name, len(rows), Counter(s for s, x in outcomes), flush=True)
    return outcomes


def capture():
    require(
        __version__ == "1.69.0" and clause_policy.GUARD == "aligned" and not clause_policy.RECOVER,
        "use the unmodified research build",
    )
    records6 = history.study()
    catalog = [r.description() for r in records6]
    require(sha(canonical(catalog)) == HISTORY, "different historical cohort")
    disabled = records("off")
    for r, (_state, actions) in zip(records6, disabled, strict=True):
        require(r.previous == actions, "baseline equivalence")
    outcomes = {label: records(label) for label in ARMS}
    save(DATA, {"input": HISTORY, "documents": catalog, "disabled": disabled, "runs": outcomes})


def gate(row, prior, base):
    return dict(
        budget_previous=within(row, prior),
        budget_long=within(row, base),
        no_extra_misses=row["miss"] <= prior["miss"],
        no_extra_exposed=row["risky"] <= prior["risky"],
        usable=100 * (prior["useful"] - row["useful"]) <= 2 * row["requests"],
    )


def calculate():
    saved = load(DATA)
    rows = saved["documents"]
    require(
        len(rows) == 1598
        and saved["input"] == HISTORY == sha(canonical(rows))
        and set(saved["runs"]) == set(ARMS),
        "stale history",
    )
    for i, (row, (status, codes)) in enumerate(zip(rows, saved["disabled"], strict=True)):
        require(i == row["key"] and codes == row["previous"], "baseline changed")
        for name, results in saved["runs"].items():
            require(len(results) == len(rows), "missing historical result")
            state, actions = results[i]
            require(
                status == state
                and len(actions) == len(codes)
                and (state == "ok" or all(x == 1 for x in actions)),
                "unverified recovery",
            )
            row[name] = actions
    reports = {}
    for kind in PANELS:
        label, _, tail = kind.partition("_")
        part = [r for r in rows if r["panel"] == label and (not tail or len(r["previous"]) == 1)]
        reports[kind] = {key: summary(part, key) for key in MODES}
    gates = {
        mode: {k: gate(t[mode], t["previous"], t["original"]) for k, t in reports.items()}
        for mode in ARMS
    }
    return dict(ledger=sha(DATA.read_bytes()), scores=reports, gate=gates)


def shipping(label):
    require(
        __version__ == "1.70.0"
        and clause_policy.GUARD == ("off" if label == "previous" else label)
        and not clause_policy.RECOVER,
        "unexpected delivery",
    )
    rows = history.study()
    actual = [scope(r) for r in rows]
    ref = load(DATA)
    expected = ref["disabled"] if label == "previous" else ref["runs"][label]
    require(
        [r.description() for r in rows] == ref["documents"] and actual == expected, "action drift"
    )
    save(
        RELEASE,
        dict(
            count=len(actual),
            mode=label,
            outputs=sha(canonical(expected)),
            ledger=sha(DATA.read_bytes()),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--shipping", choices=("previous", *ARMS))
    args = p.parse_args()
    if args.capture:
        capture()
    if args.shipping:
        shipping(args.shipping)
    result = calculate()
    if args.capture:
        save(RESULT, result)
    require(load(RESULT) == result, "different regression result")
    for k, data in result["scores"].items():
        print(
            k,
            [
                [m["miss"], m["false"], m["warn"], m["risky"], m["useful"]]
                for m in (data[i] for i in MODES)
            ],
        )
    for name, f in result["gate"].items():
        print(name, "missed tests", [(k, j) for k, v in f.items() for j, ok in v.items() if not ok])
