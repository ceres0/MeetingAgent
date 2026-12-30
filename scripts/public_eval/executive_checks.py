"""Recompute secondary, excluded-case, label and quota diagnostics for the new speakers.

These are process-local bindings in an offline CLI. The reference report and
original-reader artifacts remain immutable.
"""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import (
    executive_gate as gate,
)
from scripts.public_eval import (
    executive_ledger as ledger,
)
from scripts.public_eval import (
    executive_report as report,
)
from scripts.public_eval import (
    executive_service as service,
)
from scripts.public_eval import (
    executive_wire as wire,
)
from scripts.public_eval import (
    round_rotation as rotation,
)
from scripts.public_eval import (
    round_uncertainty as limits,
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
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "executive-candidate.md"
ALT = PUBLIC / "executive-rotated-reader.json"
ENCODER = PUBLIC / "executive-encoder.json"
STREAMS = PUBLIC / "executive-length.json"
ORDER = PUBLIC / "executive-ordering.json"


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
    from meeting_agent.studio import ownership_review
    from scripts.public_eval import executive_quota as methods

    view = ledger.load_results()[0]
    with patch.multiple(quota, gate=gate, OBS=ORDER, service=service, check=methods.check):
        if capture:
            require(tuple(ownership_review.PROFILE) == gate.ARMS, "wrong decision profiles")
            save(ORDER, methods.capture(view))
        record(PUBLIC / "executive-ranking.json", quota.study(view), capture)


def inspect(capture):
    lengths(False)
    record(PUBLIC / "executive-agreement.json", stability.readings(), capture)
    record(PUBLIC / "executive-uncertainty.json", limits.calculate(), capture)
    record(PUBLIC / "executive-leave-one.json", stability.stability(), capture)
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
