"""Run primary and temporal panels together, with identical decoding and separated results."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import route_generate as generator
from scripts.public_eval import transfer_runner as runner
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.semantic_judge import HOME, ROOT

SAMPLE = PUBLIC / "semantic-combined.json"
GRADE = PUBLIC / "semantic-readings.json"
LOCK = PUBLIC / "semantic-freeze.json"
TYPES = PUBLIC / "semantic-types.json"
VERSIONS = {
    "1.47.0": "reference",
    "1.51.0": "baseline",
    "1.52.0": "candidate",
    "1.53.0": "shipping",
}
PANELS = ("alpha", "beta", "past")


def save(path, obj):
    if path.exists():
        if obj != load(path):
            raise ValueError("different data " + path.name)
    else:
        with path.open("x") as f:
            f.write(json.dumps(obj, sort_keys=True, indent=2) + "\n")


def combine():
    batches = (
        load(PUBLIC / "semantic-sample.json")["batches"]
        | load(PUBLIC / "semantic-time-sample.json")["batches"]
    )
    combined = []
    for key in PANELS:
        path = HOME / (key + ".json")
        info = batches[key]
        if sha(path.read_bytes()) != info["input"] or len(load(path)) != info["n"]:
            raise ValueError("mismatched cohort")
        combined.extend(load(path))
    for col in [0, 2, 5, 7]:
        if len({r[col] for r in combined}) != len(combined):
            raise ValueError("duplicate item")
    raw = canonical(combined)
    path = HOME / "test.json"
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("combined sample changed")
    if not path.exists():
        path.write_bytes(raw)
    save(
        SAMPLE, {"panels": list(PANELS), "n": len(combined), "batches": batches, "input": sha(raw)}
    )


def types():
    labels = load(GRADE)
    result = {}
    for code, arm in [("p", "primary"), ("q", "second")]:
        kinds = load(HOME / f"test-{code}-labels.json")["kinds"]
        flat = "".join(labels[arm])
        expected = {str(1 + (i if code == "p" else i ^ 1)) for i, k in enumerate(flat) if k == "R"}
        if set(kinds) != expected or not set(kinds.values()) <= set("TSCO"):
            raise ValueError("incomplete risk categories")
        result[arm] = [
            kinds.get(str(1 + (i if code == "p" else i ^ 1)), "-") for i in range(len(flat))
        ]
    save(TYPES, result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--combine", action="store_true")
    g.add_argument("--generate", choices=generator.GENERATORS)
    g.add_argument("--display", choices=("p", "q"))
    g.add_argument("--lock", action="store_true")
    g.add_argument("--replay", type=Path)
    a = p.parse_args()
    with (
        patch.multiple(runner, HOME=HOME, LOCK=LOCK, GRADE=GRADE, SAMPLE=SAMPLE, VERSIONS=VERSIONS),
        runner.cohort(),
    ):
        if a.combine:
            combine()
        elif a.generate:
            for name, digest in load(LOCK)["files"].items():
                if sha((ROOT / name).read_bytes()) != digest:
                    raise ValueError("changed " + name)
            generator.generate(a.generate)
        elif a.display:
            generator.display(a.display == "q")
        elif a.lock:
            generator.lock()
            types()
        else:
            types()
            runner.replay(a.replay)


if __name__ == "__main__":
    main()
