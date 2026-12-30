"""Separate invocations of two disabled controls from executions of the real checks.

This post-registration audit never edits the recorded service answers or labels.
Use --capture with the registered candidate runtime after briefings_service.
"""

import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.public_eval import briefings_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PRIOR = PUBLIC / "briefings-wrappers.json"
FILE = service.routing("candidate")
STAMP = "4f7e9558df0357e54ce91d1e3979e3b75a15d8cc20a939918a4592ed5a37ecc8"
STUBS = {"no_appeal": "appeal_tests", "no_witness": "bindings"}


def remeasure(original):
    from meeting_agent.studio import premise_policy, relation_witness

    require(service.check("candidate") == load(service.target("candidate"))["code"], "wrong source")
    pack = load(service.HOME / "cross-pack.json")
    reading = load(service.GRADE)
    receipt = load(service.target("candidate"))
    require(
        reading["freeze"] == sha(service.LOCK.read_bytes())
        and sha(canonical(pack)) == reading["pack"] == receipt["pack"]
        and sha(service.GRADE.read_bytes()) == receipt["readings"],
        "different first answers",
    )
    result = deepcopy(original)
    for mode in (*STUBS, "compared"):
        actions = receipt["results"][mode]["actions"]
        real = Counter()
        wrappers = {mode: Counter()}

        def observe(module, key, tag, counts):
            check = getattr(module, key)

            def run(*args, **kwargs):
                counts[tag] += 1
                return check(*args, **kwargs)

            return patch.object(module, key, run)

        # Observe the implementations *before* installing identity/no-op controls.
        # Keep the original outer counters as a separate comparison.
        with (
            observe(premise_policy, "reconsider", "appeal_tests", real),
            observe(relation_witness, "find", "bindings", real),
            service.meter("candidate", {mode: Counter()}, {mode: Counter()}, wrappers),
            service.arm(mode),
        ):
            for row, (status, items), expected in zip(
                pack["rows"], reading["requests"], actions, strict=True
            ):
                require(
                    row["status"] == status
                    and service.engine.one(row, len(items), mode) == expected,
                    "decision changed",
                )
        require(wrappers[mode] == original["counts"][mode], "cannot reproduce original counts")
        for field in STUBS.values():
            require(
                real[field] == (0 if STUBS.get(mode) == field else wrappers[mode][field]),
                "wrong control",
            )
            result["counts"][mode][field] = real[field]
        print(mode, len(actions), dict(real))
    return result


def compare(original, corrected):
    expected = deepcopy(original)
    require(original["input"] == sha(service.target("candidate").read_bytes()), "different actions")
    for k, v in STUBS.items():
        require(
            expected["counts"][k][v] == expected["counts"]["compared"][v] > 0,
            "missing control observations",
        )
        expected["counts"][k][v] = 0
    require(corrected == expected, "unexpected counter change")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    if parser.parse_args().capture:
        require(sha(FILE.read_bytes()) == STAMP, "unknown original")
        first = load(FILE)
        measured = remeasure(first)
        compare(first, measured)
        require(not PRIOR.exists() or sha(PRIOR.read_bytes()) == STAMP, "conflicting wrapper log")
        if not PRIOR.exists():
            PRIOR.write_bytes(FILE.read_bytes())
        # Publish only the remeasured copy, atomically. Preserve the exact
        # original snapshot under PRIOR, including its byte-level digest.
        with TemporaryDirectory(dir=FILE.parent) as directory:
            stage = Path(directory) / FILE.name
            save(stage, measured)
            compare(load(PRIOR), load(stage))
            require(
                sha(PRIOR.read_bytes()) == sha(FILE.read_bytes()) == STAMP,
                "profile changed during audit",
            )
            stage.replace(FILE)
    require(sha(PRIOR.read_bytes()) == STAMP, "different wrapper counts")
    compare(load(PRIOR), load(FILE))
    print("verified the two disabled checks, including the untouched wrapper log")
