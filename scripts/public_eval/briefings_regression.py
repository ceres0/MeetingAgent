"""Replay all seventeen closed cohorts. Reuse the original sparse-delta validator."""

import argparse
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import briefings_history as history
from scripts.public_eval import executive_regression as prior
from scripts.public_eval import roundtables_ledger, roundtables_regression, roundtables_service
from scripts.public_eval.anchor_history import action
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HISTORY = "48213ee0efafff295e53e05a57513d094c396521a6314717130a157b2101482d"

DATA = PUBLIC / "briefings-history.json"
OUT = PUBLIC / "briefings-regression.json"
RELEASE = PUBLIC / "briefings-regression-release.json"
LATEST = OUT
ARMS = ("compared", "measured", "reserved_pair")
PANELS = (*history.PAST, *(k + "_single" for k in history.PAST[3:]))


def earlier():
    rows, before = roundtables_regression.earlier()
    for reply in roundtables_ledger.load_results("previous")[0]:
        group = reply["record"]
        items = reply["statements"]
        rows.append(
            dict(
                panel="seventeenth",
                group=str(1359 + group["cluster"]),
                key=len(rows),
                state=group["state"],
                original=[action(v, "old") for v in items],
                previous=[action(v, "delivery") for v in items],
                observed=[[v["grade"], v["detail"], v["basis"], v["other"]] for v in items],
            )
        )
    before.extend(load(roundtables_service.target("delivery"))["results"]["delivery"]["actions"])
    require(
        len(before) == len(rows) == 3538
        and sha(canonical(rows)) == HISTORY
        and all(r["previous"] == codes for r, (_, codes) in zip(rows, before, strict=True)),
        "changed reference history",
    )
    return rows, before


@contextmanager
def check():
    base = earlier()
    with patch.multiple(
        prior, ARMS=ARMS, PANELS=PANELS, DATA=DATA, HISTORY=HISTORY, earlier=lambda: base
    ):
        yield prior


def expand():
    with check() as engine:
        return engine.expand()


def calculate():
    with check() as engine:
        return engine.calculate()


def capture():
    from scripts.public_eval import briefings_features as features

    require(
        __version__ == "1.91.0" and clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER,
        "nonresearch profile",
    )
    rows, base = earlier()
    records = history.study()
    require(rows == [r.description() for r in records], "changed observations")
    results = {}
    eligible = {}
    digests = {}
    for mode in ("off", *ARMS):
        with patch.multiple(clause_policy, GUARD=mode, RECOVER=mode != "off"):
            if mode == "off":
                actions = prior.replay(records)
            else:
                logs = [features.trace(r) for r in records]
                actions = [row for row, _ in logs]
                eligible[mode] = "".join(flags for _, flags in logs)
        if mode == "off":
            require(actions == base, "baseline drift")
        else:
            results[mode] = [
                [i, row]
                for i, (row, old) in enumerate(zip(actions, base, strict=True))
                if row != old
            ]
        digests[mode] = sha(canonical(actions))
        print(mode, len(actions), Counter(s for s, _ in actions), flush=True)
    save(DATA, dict(input=HISTORY, changes=results, digests=digests))
    save(features.TRACES, dict(history=sha(DATA.read_bytes()), experiments=eligible))


def ship(name):
    dispatch = "off" if name == "previous" else name
    require(
        __version__ == "1.92.0"
        and clause_policy.GUARD == dispatch
        and clause_policy.RECOVER == (name != "previous"),
        "wrong default",
    )
    rows, runs = expand()
    items = history.study()
    require(
        [{k: v for k, v in r.items() if k not in ARMS} for r in rows]
        == [q.description() for q in items],
        "wrong delivery cohorts",
    )
    results = prior.replay(items)
    require(results == runs[dispatch], "new product does not reproduce registered choice")
    save(
        RELEASE,
        dict(
            historical=len(rows),
            selected=name,
            decisions=sha(canonical(results)),
            manifest=sha(OUT.read_bytes()),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--shipping", choices=("previous", *ARMS))
    a = p.parse_args()
    if a.capture:
        capture()
    result = calculate()
    if a.capture:
        save(OUT, result)
    require(result == load(OUT), "wrong regression")
    if a.shipping:
        ship(a.shipping)
    for k, v in result["gate"].items():
        print(
            k,
            result["changes"][k],
            result["partial"][k],
            [n for n, r in v.items() if not all(r.values())],
        )
