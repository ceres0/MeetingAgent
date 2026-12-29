"""Blind response audit with interleaved control pairs and hidden repeatability checks.

Only the first exposure to an answer supplies its primary label. Never
reuse repeated exposures or designed pairs in product or label denominators.
"""

import argparse
import json
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import cross_subtypes, exchange_anchors, exchange_controls
from scripts.public_eval import owner_wire as original
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.link_inputs import DATA, HOME, QUESTION, SAMPLE
from scripts.public_eval.semantic_runner import save

LOCK = PUBLIC / "link-freeze.json"
GRADE = PUBLIC / "link-readings.json"
GEN = PUBLIC / "link-generation.json"
TYPES = PUBLIC / "link-subtypes.json"
SECOND = PUBLIC / "link-secondary.json"
REPEAT = PUBLIC / "link-repeats.json"
CONTROL = PUBLIC / "link-anchor-labels.json"
CHECKS = 12
RETESTS = 40


@contextmanager
def study():
    with patch.multiple(
        original,
        HOME=HOME,
        SAMPLE=SAMPLE,
        DATA=DATA,
        QUESTION=QUESTION,
        LOCK=LOCK,
        GRADE=GRADE,
        GEN=GEN,
        TYPES=TYPES,
        SECOND=SECOND,
    ):
        with original.study() as current:
            yield current


def probes(rows):
    """A reporting verb swap and a purpose introduced between real utterances.
    Only authorship is known by construction. Judge purpose separately."""
    for code, make in [("voice", exchange_anchors.direct), ("aim", exchange_controls.causal)]:
        for row in sorted(rows, key=lambda r: sha((code + "/4/" + r[0]).encode())):
            pair = list(make(row))
            if not pair:
                continue
            for j, x in enumerate(pair):
                words = x["claim"]
                if code == "aim" and j:
                    words = words.replace("，因此", "，旨在促成", 1)
                refs = x["refs"]
                yield (
                    code,
                    j,
                    {
                        "key": sha(canonical([row[0], sorted(refs), words])),
                        "turns": row[-1],
                        "refs": sorted(refs),
                        "claim": words,
                    },
                )


def controls():
    seen = set()
    selection = []
    for name, side, probe in probes(load(DATA)):
        if sum(v[0] == name for v in selection) < 2 * CHECKS:
            selection.append((name, side, probe))
            require(probe["key"] not in seen, "repeated control")
            seen.add(probe["key"])
    require(len(selection) == 4 * CHECKS, "insufficient controls")
    return selection


def arrange(unique, controls_):
    rows = sorted(unique, key=lambda r: sha(("hidden-link/" + r["key"]).encode()))
    keys = {r["key"] for r in rows}
    require(len(rows) == len(keys) and len(rows) >= 2 * RETESTS, "invalid primary ledger")
    extras = defaultdict(list)
    repeat_keys = {
        r["key"] for r in sorted(rows, key=lambda r: sha(("repeat/" + r["key"]).encode()))[:RETESTS]
    }
    for i, r in enumerate(rows):
        if r["key"] in repeat_keys:
            extras[(i + len(rows) // 2) % len(rows)].append(r)
    for _, _, r in controls_:
        require(r["key"] not in keys, "control matches a natural answer")
        extras[int(r["key"][:12], 16) % len(rows)].append(r)
    return [candidate for i, v in enumerate(rows) for candidate in (v, *extras[i])]


def slate(wire):
    with wire.isolated() as engine:
        natural = engine.masked("cross")
    targets = controls()
    return arrange(natural, targets), targets


def display(wire):
    wire.check()
    save(GEN, wire.stats())
    for i, row in enumerate(slate(wire)[0], 1):
        print(
            json.dumps(
                [
                    i,
                    "关系",
                    *[str(j) + " " + s + " " + t for j, (s, t) in enumerate(row["turns"], 1)],
                    "".join(map(str, row["refs"])) + " " + row["claim"],
                ],
                ensure_ascii=False,
            )
        )


def compact(v):
    kind, basis, where, note = v
    return [kind, basis, where, note[:2] if kind in cross_subtypes.GROUPS else ""]


def seal(wire):
    wire.check()
    forms = load(HOME / "link-main.json")
    shown, controls_ = slate(wire)
    submissions = defaultdict(list)
    for i, (r, v) in enumerate(zip(shown, forms, strict=True)):
        wire.validate(v, r["turns"], r["refs"])
        if v[0] in cross_subtypes.GROUPS:
            require(v[3][:2] in cross_subtypes.GROUPS[v[0]], "missing diagnostic type")
        submissions[r["key"]].append((i, v))
    pack, order = wire.packet()
    first = [submissions[k][0][1] for k, _ in order]
    save(HOME / "cross-main.json", first)
    wire.seal()
    cross_subtypes.lock()
    repeats = []
    for key, slots in order:
        entries = submissions[key]
        if len(entries) > 1:
            (a, initial), (b, again) = entries
            require(b - a >= len(order) // 2 - 1, "adjacent repeat")
            repeats.append([slots[0], b - a, compact(initial), compact(again)])
    require(len(repeats) == RETESTS, "incomplete repeated panel")
    tests = []
    for name, side, r in controls_:
        [(number, v)] = submissions[r["key"]]
        tests.append([name, side, compact(v)])
    save(
        REPEAT,
        {
            "grades": sha(GRADE.read_bytes()),
            "screen": sha(canonical([v["key"] for v in shown])),
            "count": len(shown),
            "repeats": repeats,
            "controls": tests,
        },
    )
    print(
        "first answers, repeated readings, added controls",
        len(pack["rows"]),
        len(repeats),
        len(tests),
    )


def read(folder):
    from scripts.public_eval import exchange_second as reader
    from scripts.public_eval.cross_reader import prompt

    with study() as wire, patch.multiple(reader, HOME=HOME, prompt=prompt):
        wire.check()
        with wire.isolated() as engine:
            reader.solve(folder, "owner", engine.masked("cross"))
        reader.solve(folder, "control", [x for _, _, x in controls()])


def secondary():
    from scripts.public_eval.cross_assessment import THRESHOLD, codes

    with study():
        original.secondary()
    info = load(HOME / "control-review/result.json")
    require(
        [k for k, _, _ in info["rows"]] == [r["key"] for _, _, r in controls()],
        "wrong control votes",
    )
    save(
        CONTROL,
        {
            "primary": sha(REPEAT.read_bytes()),
            "cost": {k: v for k, v in info.items() if k != "rows"},
            "codes": codes([(a, b) for _, a, b in info["rows"]], THRESHOLD),
        },
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=original.engine.SIZES)
    g.add_argument("--reader", type=Path)
    for option in ("display", "seal", "secondary", "restore", "probe"):
        g.add_argument("--" + option, action="store_true")
    a = p.parse_args()
    if a.reader:
        read(a.reader)
    elif a.secondary:
        secondary()
    elif a.probe:
        print(len(controls()), "held-out controls")
    else:
        with study() as wire:
            if a.generate:
                wire.check()
                with wire.isolated() as engine:
                    engine.generate("cross", a.generate)
            elif a.display:
                display(wire)
            elif a.seal:
                seal(wire)
            else:
                original.restore()


if __name__ == "__main__":
    main()
