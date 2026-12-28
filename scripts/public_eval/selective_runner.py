"""Use the original generator and wire replay under an isolated cohort namespace."""

import argparse
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import semantic_runner as first
from scripts.public_eval import semantic_second as secondary
from scripts.public_eval import transfer_runner as replay
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.selective_inputs import HOME, SAMPLE
from scripts.public_eval.semantic_judge import ROOT

LOCK = PUBLIC / "selective-freeze.json"
GRADE = PUBLIC / "selective-readings.json"
TYPES = PUBLIC / "selective-types.json"
NOTES = PUBLIC / "selective-precision.json"
VERSIONS = {"1.47.0": "reference", "1.51.0": "baseline", "1.54.0": "candidate", "1.55.0": "release"}
generator = first.generator


def check():
    spec = load(LOCK)
    for name, h in spec["files"].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or sha(path.read_bytes()) != h:
            raise ValueError("changed " + name)
    return spec


def extra():
    p = load(HOME / "test-p-labels.json")
    approx = p["precision_only"]
    kind = load(TYPES)["primary"]
    if sorted(set(approx)) != approx or any(
        i < 1 or i > len(kind) or kind[i - 1] != "S" for i in approx
    ):
        raise ValueError("incorrect approximation marker")
    first.save(NOTES, {"precision_only": approx, "second_cost": load(HOME / "second-cost.json")})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=generator.GENERATORS)
    g.add_argument("--display", choices=("p", "q"))
    g.add_argument("--second", action="store_true")
    g.add_argument("--lock", action="store_true")
    g.add_argument("--replay", type=Path)
    a = p.parse_args()
    with (
        patch.multiple(first, HOME=HOME, SAMPLE=SAMPLE, LOCK=LOCK, GRADE=GRADE, TYPES=TYPES),
        patch.multiple(replay, HOME=HOME, SAMPLE=SAMPLE, LOCK=LOCK, GRADE=GRADE, VERSIONS=VERSIONS),
        replay.cohort(),
    ):
        if a.generate:
            check()
            generator.generate(a.generate)
        elif a.display:
            generator.display(a.display == "q")
        elif a.second:
            with patch.multiple(secondary, HOME=HOME, SAMPLE=SAMPLE):
                secondary.run()
        elif a.lock:
            generator.lock()
            first.types()
            extra()
        else:
            first.types()
            extra()
            replay.replay(a.replay)


if __name__ == "__main__":
    main()
