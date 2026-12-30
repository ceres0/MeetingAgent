"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import dialogues_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "roundtables-v1"
GRADE = PUBLIC / "roundtables-readings.json"
LOCK = PUBLIC / "roundtables-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "roundtables-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.87.0": "replica",
    "1.88.0": "current",
    "1.89.0": "candidate",
    "1.90.0": "delivery",
}
ARMS = ("traced", "careful_trace", "narrow_trace")
THRESHOLDS = prior.THRESHOLDS
FIXED = {"joint_low": 1.5, "joint": 2.0, "joint_high": 2.5}
EXTRA = (
    *FIXED,
    "no_second",
    "no_discourse",
    "no_router",
    *THRESHOLDS,
    "fixed_both",
    "base_only",
    "no_context",
    "no_proof",
    "no_limit",
    "no_probe",
    "no_byline",
    "no_organization",
    "no_qualifier",
    "old_numeric",
    "no_numeric",
    "no_recovery",
    "new_strict",
    "exhaustive",
)
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "replica": ("grounded",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"roundtables-run-{side}.json"


def fees(side):
    return PUBLIC / f"roundtables-fees-{side}.json"


def check(side):
    folder = Path(claim_guard.__file__).parent
    toggle = folder / "clause_policy.py"
    actual = dict(
        studio=stamp(folder), dispatch=sha(toggle.read_bytes()) if toggle.is_file() else None
    )
    contract = load(LOCK)
    if side == "delivery":
        require(
            actual["studio"] == contract["versions"]["candidate"]["studio"]
            and actual["dispatch"] in contract["profiles"].values(),
            "unexpected product",
        )
    else:
        require(actual == contract["versions"][side], "unexpected replay code")
    if side not in ("candidate", "delivery"):
        prior.check(dict(replica="candidate", current="delivery").get(side, side))
    else:
        from meeting_agent.studio import clause_policy, slot_router

        require(
            clause_policy.RECOVER == clause_policy.traced()
            and tuple(slot_router.PROFILE) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


def fixed_decision(limit):
    """The scorer, evidence units and hard contrasts are identical in all settings."""
    from meeting_agent.studio import slot_router

    def choose(kind, score, cut, reading, delta):
        margin = slot_router.general(reading)
        if reading.view and slot_router.direct(reading.view.channel, reading.view.values):
            return "slot"
        if score >= slot_router.MINIMUM and margin >= limit:
            return "original"
        return None

    return choose


def older_review(*args, **kwargs):
    from meeting_agent.studio import topic_router

    return topic_router.review(*args, **(kwargs | dict(mode="grounded")))


@contextmanager
def arm(mode):
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "previous", "balanced", "strict", "grounded", "current", "delivery"),
            "unexpected label",
        )
        yield
        return
    from meeting_agent.studio import (
        clause_policy as policy,
    )
    from meeting_agent.studio import (
        probe_policy as probe,
    )
    from meeting_agent.studio import (
        slot_router,
        speech_scope,
    )
    from scripts.public_eval import turns_service

    require(policy.GUARD == ARMS[0] and policy.RECOVER, "wrong starting policy")
    with ExitStack() as stack:
        enable = stack.enter_context
        if mode in ARMS:
            enable(patch.object(policy, "GUARD", mode))
        elif mode == "exhaustive":
            enable(turns_service.arm("exhaustive"))
            enable(patch.object(probe, "needed", lambda *_: True))
            enable(patch.object(slot_router, "should_confirm", lambda *_: True))
        elif mode in FIXED:
            enable(patch.object(slot_router, "inspect_decision", fixed_decision(FIXED[mode])))
        elif mode == "no_second":
            enable(patch.object(slot_router, "should_confirm", lambda *_: False))
        elif mode == "no_discourse":
            enable(patch.object(speech_scope, "reconsider", lambda *_: None))
            enable(patch.object(speech_scope, "collaborative", lambda *_: False))
        elif mode == "no_router":
            enable(patch.object(slot_router, "review", older_review))
        else:
            # Delegate the original controls under their own initial policy.
            # The override is restored before running the live checker.
            with patch.object(policy, "GUARD", prior.ARMS[0]):
                enable(prior.arm(mode))
            if mode in (*THRESHOLDS, "fixed_both", "base_only"):
                enable(
                    patch.object(
                        slot_router,
                        "review",
                        prior.fixed_review if mode == "fixed_both" else older_review,
                    )
                )
        if mode in (*FIXED, "exhaustive"):
            enable(patch.object(slot_router, "only_direct", lambda *_: False))
            enable(patch.object(slot_router, "needed", lambda *_: True))
        yield


def routing(side):
    return PUBLIC / f"roundtables-profile-{side}.json"


@contextmanager
def meter(side, values, local, extra):
    with prior.meter(side, values, local):
        if side not in ("candidate", "delivery"):
            yield
            return
        from meeting_agent.studio import slot_alignment, slot_router, speech_scope

        call = engine.one

        def one(row, n, mode):
            counts = extra[mode]

            def count(module, key, stamp):
                original = getattr(module, key)

                def wrap(*a, **kw):
                    counts[stamp] += 1
                    return original(*a, **kw)

                return patch.object(module, key, wrap)

            with (
                count(slot_router, "corroborate", "confirm"),
                count(slot_router, "general", "joint"),
                count(slot_alignment, "examine", "frames"),
                count(speech_scope, "reconsider", "discourse"),
                count(speech_scope, "collaborative", "joint_speaker"),
            ):
                return call(row, n, mode)

        with patch.object(engine, "one", one):
            yield


def run(controls):
    side = PANELS[__version__]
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
            from scripts.public_eval import roundtables_wire

            with roundtables_wire.study():
                engine.prepare_controls()
            return
        values = {k: Counter() for k in MODES[side]}
        local = {k: Counter() for k in MODES[side]}
        extra = {k: Counter() for k in MODES[side]}
        with meter(side, values, local, extra):
            engine.replay()
    if side in ("candidate", "delivery"):
        save(routing(side), dict(input=sha(target(side).read_bytes()), counts=extra))
        save(
            fees(side),
            dict(counts=values, comparisons=local, actions=sha(target(side).read_bytes())),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    run(p.parse_args().controls)
