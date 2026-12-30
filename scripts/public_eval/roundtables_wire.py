"""Independent immutable pairing, recognition and retention for the seventeenth study."""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import clause_wire as engine
from scripts.public_eval import (
    cross_reader,
    exchange_second,
    exchange_wire,
    industry_reader,
    link_wire,
    roundtables_contrasts,
)
from scripts.public_eval import roundtables_inputs as inputs
from scripts.public_eval.anchor_wire import probe
from scripts.public_eval.enterprise_archive import PUBLIC
from scripts.public_eval.round_wire import citation
from scripts.public_eval.turns_generate import generate

HOME = inputs.HOME
BIND = PUBLIC / "roundtables-binding.json"
LOCK = PUBLIC / "roundtables-freeze.json"
GEN = PUBLIC / "roundtables-generation.json"
GRADE = PUBLIC / "roundtables-readings.json"
SECOND = PUBLIC / "roundtables-secondary.json"
PACK = HOME / "cross-pack.json"
PAIRS = 10
REPEATS = 20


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
        patch.object(cross_reader, "prompt", industry_reader.prompt),
        patch.object(link_wire.exchange_controls, "causal", roundtables_contrasts.contrast),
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
