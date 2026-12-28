"""Bind the unchanged masked generation and service protocol to the replication files."""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import route_generate as generator
from scripts.public_eval import transfer_runner as runner
from scripts.public_eval.confirm_inputs import HOME, PUBLIC, SAMPLE

GRADE = PUBLIC / "confirm-readings.json"
LOCK = PUBLIC / "confirm-freeze.json"


@contextmanager
def cohort():
    files = {"HOME": HOME, "SAMPLE": SAMPLE, "GRADE": GRADE, "LOCK": LOCK}
    versions = {**runner.VERSIONS, "1.50.0": "intermediate", "1.51.0": "candidate"}
    with patch.multiple(runner, **files, VERSIONS=versions), runner.cohort():
        yield


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=generator.GENERATORS)
    g.add_argument("--display", choices=("p", "q"))
    g.add_argument("--lock", action="store_true")
    g.add_argument("--replay", type=Path)
    a = p.parse_args()
    with cohort():
        if a.generate:
            generator.generate(a.generate)
        elif a.display:
            generator.display(a.display == "q")
        elif a.lock:
            generator.lock()
        else:
            runner.replay(a.replay)
