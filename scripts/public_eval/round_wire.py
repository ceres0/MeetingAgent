"""Independent immutable pairing, recognition and retention for the tenth study."""

import argparse
import re
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import clause_wire as engine
from scripts.public_eval import exchange_second, exchange_wire
from scripts.public_eval import round_inputs as inputs
from scripts.public_eval.anchor_wire import generate, probe
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, sha

HOME = inputs.HOME
BIND = PUBLIC / "round-binding.json"
LOCK = PUBLIC / "round-freeze.json"
GEN = PUBLIC / "round-generation.json"
GRADE = PUBLIC / "round-readings.json"
SECOND = PUBLIC / "round-secondary.json"
PACK = HOME / "cross-pack.json"
PAIRS = 16
REPEATS = 56


def citation(window):
    """Keep the same quote and attribution. Cite a different turn of that
    speaker if practical, so a speaker-only shortcut does not solve the task.
    """
    turns = window[-1]
    options = []
    for i, (who, a) in enumerate(turns, 1):
        if not 16 <= len(a) <= 155 or re.search(r"[「」?？]", a):
            continue
        if sum(a in text for _, text in turns) != 1:
            continue
        for j, (actor, b) in enumerate(turns, 1):
            if j == i or sum(a[k : k + 4] not in b for k in range(len(a) - 3)) < 8:
                continue
            options.append((who != actor, abs(55 - len(a)), abs(i - j), i, j))
    if not options:
        return
    _, _, _, i, j = min(options)
    who, answer = turns[i - 1]
    text = who + "说：「" + answer + "」"
    for side, refs in enumerate(([i], [j])):
        yield (
            "citation",
            side,
            dict(key=sha(canonical([window[0], refs, text])), turns=turns, refs=refs, claim=text),
        )


@contextmanager
def study():
    # Temporary overrides are used only by these single-process CLI tools.
    with (
        patch.multiple(
            engine,
            inputs=inputs,
            HOME=HOME,
            BIND=BIND,
            LOCK=LOCK,
            GEN=GEN,
            GRADE=GRADE,
            SECOND=SECOND,
            PACK=PACK,
            PAIRS=PAIRS,
            REPEATS=REPEATS,
        ),
        patch.object(exchange_second, "BATCH", 4),
        patch.object(engine.witness_wire, "citation", citation),
    ):
        yield engine


def restore():
    with study() as run:
        return run.restore()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    for key in ("calibrate", "probe", "display", "seal", "secondary", "restore"):
        group.add_argument("--" + key, action="store_true")
    group.add_argument("--reader", type=Path)
    group.add_argument("--generate", choices=exchange_wire.SIZES)
    a = p.parse_args()
    with study() as run:
        if a.calibrate:
            run.calibrate()
        elif a.probe:
            probe(run)
        elif a.generate:
            generate(run, a.generate)
        elif a.display:
            run.display()
        elif a.seal:
            run.seal()
        elif a.reader:
            run.read(a.reader)
        elif a.secondary:
            run.secondary()
        elif a.restore:
            print("verified", len(run.restore()))
