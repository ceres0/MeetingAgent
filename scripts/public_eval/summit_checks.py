"""Recompute secondary, excluded-case, label and quota diagnostics for the new speakers.

These are process-local bindings in an offline CLI. The reference report and
original-reader artifacts remain immutable.
"""

import argparse
import re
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
    summit_gate as gate,
)
from scripts.public_eval import (
    summit_ledger as ledger,
)
from scripts.public_eval import (
    summit_report as report,
)
from scripts.public_eval import (
    summit_service as service,
)
from scripts.public_eval import (
    summit_wire as wire,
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
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "summit-candidate.md"
ALT = PUBLIC / "summit-rotated-reader.json"
ENCODER = PUBLIC / "summit-encoder.json"
STREAMS = PUBLIC / "summit-length.json"
ORDER = PUBLIC / "summit-ordering.json"


TOKEN = re.compile(r"(发言人|提问)([A-Z])(?![A-Za-z])")


def rotate(row):
    # Rotate identifiers only. Keep the publisher's company and role tags
    # unchanged; any unbound shorthand makes this diagnostic ineligible.
    ids = set()
    for who, _ in row["turns"]:
        if not (m := re.fullmatch(r"(发言人|提问)([A-Z])(?:（[^（）]{2,32}）)?", who)):
            return None
        ids.add(m[1] + m[2])
    text = "\n".join([row["claim"], *(s for _, s in row["turns"])])
    if {m[0] for m in TOKEN.finditer(text)} - ids or set(
        rotation.BARE.findall(TOKEN.sub(" ", text))
    ) & {t[-1] for t in ids}:
        return None

    def flip(value):
        return TOKEN.sub(lambda m: m[1] + chr(65 + (ord(m[2]) - 65 + 13) % 26), value)

    turns = [[flip(n), flip(t)] for n, t in row["turns"]]
    claim = flip(row["claim"])
    require(
        [[flip(a), flip(b)] for a, b in turns] == row["turns"] and flip(claim) == row["claim"],
        "nonreversible label",
    )
    other = dict(turns=turns, claim=claim, refs=row["refs"])
    return other | dict(key=sha(canonical(other)))


@contextmanager
def session():
    with (
        patch.multiple(third, wire=wire, OUT=ENCODER),
        patch.multiple(length, wire=wire, OUT=STREAMS),
        patch.multiple(rotation, wire=wire, OUTPUT=ALT, rotate=rotate),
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
    from meeting_agent.studio import probe_policy
    from scripts.public_eval import summit_quota as methods

    view = ledger.load_results()[0]
    metadata = load(wire.inputs.SAMPLE)["metadata"]
    for q in view:
        for row in q["statements"]:
            row["source"] = "joint" if metadata[row["key"]][2] else "business"
    with patch.multiple(quota, gate=gate, OBS=ORDER, service=service, check=methods.check):
        if capture:
            require(tuple(probe_policy.PROFILE) == gate.ARMS, "wrong decision profiles")
            save(ORDER, methods.capture(view))
        record(PUBLIC / "summit-ranking.json", quota.study(view), capture)


def inspect(capture):
    lengths(False)
    record(PUBLIC / "summit-agreement.json", stability.readings(), capture)
    record(PUBLIC / "summit-uncertainty.json", limits.calculate(), capture)
    record(PUBLIC / "summit-leave-one.json", stability.stability(), capture)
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
