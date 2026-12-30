"""Delta-only replay of all twelve closed studies, including partial numeric outcomes."""

import argparse
from collections import Counter
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import anchor_regression as base
from scripts.public_eval import clause_service, trio_ledger, trio_service
from scripts.public_eval import executive_history as history
from scripts.public_eval import trio_regression as previous
from scripts.public_eval.anchor_history import action
from scripts.public_eval.clause_regression import summary
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "executive-history.json"
OUT = PUBLIC / "executive-regression.json"
RELEASE = PUBLIC / "executive-regression-release.json"
LATEST = OUT
HISTORY = "ca9887a2d2837965e554a2dead64235197eef74879b7dc678cec1dad6e45b0d9"
ARMS = ("attributed", "deliberate", "limited")
PANELS = (*history.PAST, *(k + "_single" for k in history.PAST[3:]))


def earlier():
    base = load(previous.DATA)
    rows = base["documents"]
    before = base["runs"]["off"]
    recent = trio_ledger.load_results("previous")[0]
    for reply in recent:
        group = reply["record"]
        items = reply["statements"]
        rows.append(
            dict(
                panel="twelfth",
                group=str(1189 + group["cluster"]),
                key=len(rows),
                state=group["state"],
                original=[action(v, "old") for v in items],
                previous=[action(v, "delivery") for v in items],
                observed=[[v["grade"], v["detail"], v["basis"], v["other"]] for v in items],
            )
        )
    before.extend(load(trio_service.target("delivery"))["results"]["delivery"]["actions"])
    require(
        len(before) == len(rows) == 3158
        and sha(canonical(rows)) == HISTORY
        and all(r["previous"] == codes for r, (_, codes) in zip(rows, before, strict=True)),
        "different historical labels or actions",
    )
    return rows, before


def replay(items):
    # The earlier daily harness recorded every non-error as ok. This runner
    # also checks partial_validation and the original count of numeric losses.
    return [
        ["excluded", []]
        if not r.labels and r.panel in history.PAST[:3]
        else clause_service.one(r.row, len(r.labels), "daily")
        for r in items
    ]


def capture():
    require(
        __version__ == "1.81.0" and clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER,
        "not the research profile",
    )
    rows, prior = earlier()
    items = history.study()
    require(rows == [r.description() for r in items], "changed source position")
    changes = {}
    digests = {}
    for name in ("off", *ARMS):
        with patch.multiple(clause_policy, GUARD=name, RECOVER=name != "off"):
            out = replay(items)
        if name == "off":
            require(out == prior, "previous default not reproduced")
        else:
            changes[name] = [
                [i, value]
                for i, (v, value) in enumerate(zip(prior, out, strict=True))
                if v != value
            ]
        digests[name] = sha(canonical(out))
        print(name, len(out), Counter(k for k, _ in out), flush=True)
    save(DATA, dict(input=HISTORY, changes=changes, digests=digests))


def expand():
    rows, before = earlier()
    manifest = load(DATA)
    require(
        manifest["input"] == HISTORY
        and set(manifest["changes"]) == set(ARMS)
        and set(manifest["digests"]) == {"off", *ARMS}
        and manifest["digests"]["off"] == sha(canonical(before)),
        "bad history reference",
    )
    runs = {"off": before}
    for name in ARMS:
        values = list(before)
        last = -1
        for i, entry in manifest["changes"][name]:
            require(
                type(i) is int and last < i < len(values) and entry != before[i],
                "duplicate or unchanged outcome",
            )
            state, new = entry
            old, prior = before[i]
            require(
                len(new) == len(prior) == len(rows[i]["observed"])
                and all(type(a) is int and a in (0, 1, 2) for a in new)
                and (
                    (state == old == "ok")
                    or (state == "partial" and old in VALUE_ERRORS and 0 < new.count(1) < len(new))
                ),
                "unregistered partial result",
            )
            last = i
            values[i] = entry
        require(sha(canonical(values)) == manifest["digests"][name], "changed historical replay")
        runs[name] = values
        for r, (_, a) in zip(rows, values, strict=True):
            r[name] = a
    for row in rows:
        for x, y, z in zip(*(row[m] for m in ARMS), strict=True):
            require((x == 1 or y != 1) and (y == 1 or z != 1), "inverted margin")
    return rows, runs


def calculate():
    rows, runs = expand()
    stats = {}
    gates = {m: {} for m in ARMS}
    for panel in PANELS:
        cohort, _, single = panel.partition("_")
        subset = [
            r for r in rows if r["panel"] == cohort and (not single or len(r["observed"]) == 1)
        ]
        stats[panel] = {k: summary(subset, k) for k in ("original", "previous", *ARMS)}
        for k in ARMS:
            group = stats[panel]
            gates[k][panel] = base.gate(group[k], group["previous"], group["original"])
    partial = {}
    for k in ARMS:
        chosen = [r for r, (state, _) in zip(rows, runs[k], strict=True) if state == "partial"]
        partial[k] = dict(requests=len(chosen), **previous.flow(chosen, k))
    return dict(
        ledger=sha(DATA.read_bytes()),
        scores=stats,
        gate=gates,
        changes={k: previous.flow(rows, k) for k in ARMS},
        partial=partial,
    )


def ship(name):
    selected = "off" if name == "previous" else name
    require(
        __version__ == "1.82.0"
        and clause_policy.GUARD == selected
        and clause_policy.RECOVER == (name != "previous"),
        "wrong deployment",
    )
    rows, runs = expand()
    items = history.study()
    require(
        [{k: v for k, v in r.items() if k not in ARMS} for r in rows]
        == [r.description() for r in items],
        "different delivery set",
    )
    actions = replay(items)
    require(actions == runs[selected], "delivery disagrees")
    save(
        RELEASE,
        dict(
            historical=len(actions),
            selected=name,
            decisions=sha(canonical(actions)),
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
    require(load(OUT) == result, "updated regression result")
    if a.shipping:
        ship(a.shipping)
    for k, v in result["gate"].items():
        print(
            k,
            result["changes"][k],
            result["partial"][k],
            [label for label, r in v.items() if not all(r.values())],
        )
