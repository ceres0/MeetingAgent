"""Independent version replays with measured ownership, bridge and isolation ablations."""

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import trio_service as earlier
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = earlier.HOME.parent / "executive-v1"
GRADE = PUBLIC / "executive-readings.json"
LOCK = PUBLIC / "executive-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "executive-probes.json"
DISPATCH = earlier.DISPATCH
engine = earlier.engine
stamp = earlier.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.79.0": "replica",
    "1.80.0": "current",
    "1.81.0": "candidate",
    "1.82.0": "delivery",
}
ARMS = ("attributed", "deliberate", "limited")
THRESHOLDS = {"uniform": 2.0, "uniform_high": 2.5, "flat": 1.25, "recover_only": 1e6}
EXTRA = (*THRESHOLDS, "no_contrast", "no_recovery", "no_numeric", "new_strict", "exhaustive")
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "replica": ("confirming",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"executive-run-{side}.json"


def fees(side):
    return PUBLIC / f"executive-fees-{side}.json"


def check(side):
    folder = Path(claim_guard.__file__).parent
    policy = folder / "clause_policy.py"
    actual = dict(
        studio=stamp(folder), dispatch=sha(policy.read_bytes()) if policy.is_file() else None
    )
    contract = load(LOCK)
    if side == "delivery":
        require(
            actual["studio"] == contract["versions"]["candidate"]["studio"]
            and actual["dispatch"] in contract["profiles"].values(),
            "different shipping source",
        )
    else:
        require(actual == contract["versions"][side], "different replay source")
    if side in ("old", "previous", "replica", "current"):
        earlier.check(
            {"previous": "current", "replica": "candidate", "current": "delivery"}.get(side, side)
        )
    else:
        from meeting_agent.studio import clause_policy, ownership_review

        require(
            clause_policy.RECOVER == clause_policy.ownership()
            and tuple(ownership_review.PROFILE) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong profile",
        )
    return actual


def arm(mode):
    if mode == "confirming":
        return earlier.arm(mode)
    if mode == "exhaustive":
        return earlier.prior.arm(mode)
    if mode not in (*ARMS, *EXTRA):
        return nullcontext()
    from meeting_agent.studio import clause_policy, ownership_review

    require(clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER, "unexpected initial setting")
    if mode in ARMS:
        return patch.object(clause_policy, "GUARD", mode)
    if mode in THRESHOLDS:
        return patch.object(ownership_review, "cut", lambda *_: THRESHOLDS[mode])
    if mode == "no_numeric":
        return patch.object(clause_policy, "RECOVER", False)
    if mode in ("no_recovery", "no_contrast"):
        key = "restore" if mode == "no_recovery" else "additional"
        return patch.object(ownership_review, key, lambda *_: None)
    require(mode == "new_strict", "unknown profile")
    return nullcontext()


@contextmanager
def meter(side, values):
    if side not in ("candidate", "delivery"):
        yield
        return
    from meeting_agent.studio import ownership_review as policy

    with earlier.meter(side, values):
        call = engine.one

        def one(row, n, mode):
            counts = values[mode]

            def account(key, fn, skip=None):
                if mode == skip:
                    return nullcontext()
                saved = getattr(policy, fn)

                def track(*a, **kw):
                    counts[key] += 1
                    result = saved(*a, **kw)
                    if result:
                        counts[key + "_hit"] += 1
                    return result

                return patch.object(policy, fn, track)

            with (
                account("graphs", "additional", "no_contrast"),
                account("blocks", "restore", "no_recovery"),
                account("isolation", "independent", "no_numeric"),
            ):
                status, codes = call(row, n, mode)
                if status == "partial":
                    counts["partially_visible"] += 1
                return [status, codes]

        with patch.object(engine, "one", one):
            yield


def run(controls):
    side = PANELS[__version__]
    values = {k: Counter() for k in MODES[side]}
    with (
        patch.object(engine, "target", target),
        patch.multiple(
            engine,
            HOME=HOME,
            LOCK=LOCK,
            GRADE=GRADE,
            PANELS=PANELS,
            MODES=MODES,
            RAW=RAW,
            INDEX=INDEX,
            verify=check,
            arm=arm,
        ),
    ):
        if controls:
            from scripts.public_eval import executive_wire

            with executive_wire.study():
                engine.prepare_controls()
            return
        with meter(side, values):
            engine.replay()
    if side in ("candidate", "delivery"):
        save(fees(side), dict(counts=values, actions=sha(target(side).read_bytes())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    run(p.parse_args().controls)
