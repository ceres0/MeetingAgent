"""Replay all sixteen closed cohorts. Reuse the original sparse-delta validator."""

import argparse
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import dialogues_ledger, dialogues_regression, dialogues_service
from scripts.public_eval import executive_regression as prior
from scripts.public_eval import roundtables_history as history
from scripts.public_eval.anchor_history import action
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HISTORY = "15f39bca1f01309177ad258c1256848cb4a51a3ad6eecaff76d6179955b4fc97"

DATA = PUBLIC / "roundtables-history.json"
OUT = PUBLIC / "roundtables-regression.json"
RELEASE = PUBLIC / "roundtables-regression-release.json"
LATEST = OUT
ARMS = ("traced", "careful_trace", "narrow_trace")
PANELS = (*history.PAST, *(k + "_single" for k in history.PAST[3:]))


def earlier():
    rows, before = dialogues_regression.earlier()
    for reply in dialogues_ledger.load_results("previous")[0]:
        group = reply["record"]
        items = reply["statements"]
        rows.append(
            dict(
                panel="sixteenth",
                group=str(1331 + group["cluster"]),
                key=len(rows),
                state=group["state"],
                original=[action(v, "old") for v in items],
                previous=[action(v, "delivery") for v in items],
                observed=[[v["grade"], v["detail"], v["basis"], v["other"]] for v in items],
            )
        )
    before.extend(load(dialogues_service.target("delivery"))["results"]["delivery"]["actions"])
    require(
        len(before) == len(rows) == 3494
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
    require(
        __version__ == "1.89.0" and clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER,
        "nonresearch profile",
    )
    rows, base = earlier()
    records = history.study()
    require(rows == [r.description() for r in records], "changed observations")
    results = {}
    digests = {}
    for mode in ("off", *ARMS):
        with patch.multiple(clause_policy, GUARD=mode, RECOVER=mode != "off"):
            actions = prior.replay(records)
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


def ship(name):
    dispatch = "off" if name == "previous" else name
    require(
        __version__ == "1.90.0"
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
