"""One immutable mixed-source test with an independent first-read commitment."""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import anchor_inputs as inputs
from scripts.public_eval import clause_wire as engine
from scripts.public_eval import exchange_second, exchange_wire
from scripts.public_eval.enterprise_archive import PUBLIC
from scripts.public_eval.enterprise_verify import require

HOME = inputs.HOME
BIND = PUBLIC / "anchor-binding.json"
LOCK = PUBLIC / "anchor-freeze.json"
GEN = PUBLIC / "anchor-generation.json"
GRADE = PUBLIC / "anchor-readings.json"
SECOND = PUBLIC / "anchor-secondary.json"
PACK = HOME / "cross-pack.json"
PAIRS = 12
REPEATS = 48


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
    ):
        yield engine


def restore():
    with study() as run:
        return run.restore()


def probe(run):
    with run.session() as env, env.isolated() as model:
        docs = model.source("cross")
        require(
            all(model.applies(model.question(r), len(r[-1])) for r in docs), "question not eligible"
        )
        ids = run.witness_wire.targets(docs, set())
        print(len(docs), len(ids), "reserved control statements")


def generate(run, model):
    with run.session() as env, env.isolated() as llm:
        env.check()
        llm.generate("cross", model)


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
