"""Recompute secondary, excluded-case, label and quota diagnostics for the new speakers.

These are process-local bindings in an offline CLI. The reference report and
original-reader artifacts remain immutable.
"""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import (
    round_rotation as rotation,
)
from scripts.public_eval import (
    round_uncertainty as limits,
)
from scripts.public_eval import (
    trio_gate as gate,
)
from scripts.public_eval import (
    trio_ledger as ledger,
)
from scripts.public_eval import (
    trio_report as report,
)
from scripts.public_eval import (
    trio_service as service,
)
from scripts.public_eval import (
    trio_wire as wire,
)
from scripts.public_eval import (
    turns_diagnostics as stability,
)
from scripts.public_eval import (
    turns_encoder as third,
)
from scripts.public_eval import (
    turns_length as length,
)
from scripts.public_eval import (
    turns_queue as quota,
)
from scripts.public_eval import (
    turns_wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "trio-candidate.md"
ALT = PUBLIC / "trio-rotated-reader.json"
ENCODER = PUBLIC / "trio-encoder.json"
STREAMS = PUBLIC / "trio-length.json"
ORDER = PUBLIC / "trio-ordering.json"


@contextmanager
def session():
    with (
        patch.multiple(third, wire=wire, OUT=ENCODER),
        patch.multiple(length, wire=wire, OUT=STREAMS),
        patch.multiple(rotation, wire=wire, OUTPUT=ALT),
        patch.multiple(
            stability, ledger=ledger, gate=gate, report=report, wire=wire, ALT=ALT, PLAN=PLAN
        ),
        patch.multiple(limits, round_ledger=ledger, round_report=report, gate=gate, PLAN=PLAN),
    ):
        yield


def record(file, obj, capture):
    if capture:
        save(file, obj)
    require(load(file) == obj, "changed diagnostic " + file.name)
    print("checked", file.name)


def lengths(capture):
    if capture:
        save(STREAMS, length.summarize(*length.capture()))
    data = load(STREAMS)
    record(STREAMS, length.summarize(data["records"], data["pairs"]), False)


def encoder():
    result = third.capture()
    if ENCODER.exists():
        result["elapsed_ms"] = load(ENCODER)["elapsed_ms"]
    record(ENCODER, result, True)
    card = load(wire.GRADE)
    print("matched", len(third.assessment(result, len(card["entries"]) + len(card["controls"]))))


def ranking(capture):
    from meeting_agent.studio import chain_review, chain_weights

    view = ledger.load_results()[0]
    cuts = {
        k: dict.fromkeys(chain_weights.CUTS["linked"], z) for k, z in chain_review.RECHECK.items()
    }
    with (
        patch.multiple(turns_wire, PACK=wire.PACK, GRADE=wire.GRADE),
        patch.multiple(
            quota,
            gate=gate,
            OBS=ORDER,
            service=service,
            CANDIDATES=(*gate.ARMS, "uniform", "uniform_high", "recover_only"),
        ),
        patch.dict(chain_weights.CUTS, cuts),
    ):
        if capture:
            save(ORDER, quota.capture(view))
        result = quota.study(view)
        record(PUBLIC / "trio-ranking.json", result, capture)


def inspect(capture):
    lengths(False)
    record(PUBLIC / "trio-agreement.json", stability.readings(), capture)
    record(PUBLIC / "trio-uncertainty.json", limits.calculate(), capture)
    record(PUBLIC / "trio-leave-one.json", stability.stability(), capture)
    ranking(capture)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--reader", type=Path)
    for mode in ("encoder", "lengths", "seal", "write"):
        g.add_argument("--" + mode, action="store_true")
    a = p.parse_args()
    with session():
        if a.reader:
            rotation.read(a.reader)
        elif a.seal:
            rotation.seal()
        elif a.encoder:
            encoder()
        elif a.lengths:
            lengths(True)
        else:
            inspect(a.write)
