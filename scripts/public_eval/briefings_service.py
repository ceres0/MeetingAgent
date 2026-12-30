"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import roundtables_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "briefings-v1"
GRADE = PUBLIC / "briefings-readings.json"
LOCK = PUBLIC / "briefings-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "briefings-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.89.0": "replica",
    "1.90.0": "current",
    "1.91.0": "candidate",
    "1.92.0": "delivery",
}
ARMS = ("compared", "measured", "reserved_pair")
THRESHOLDS = prior.THRESHOLDS
FIXED = prior.FIXED
SUPPORT = {"single_low": 1.5, "single": 2.0, "single_high": 2.5}
EXTRA = (
    *FIXED,
    *SUPPORT,
    "no_further",
    "no_appeal",
    "no_witness",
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
    "replica": ("traced",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"briefings-run-{side}.json"


def fees(side):
    return PUBLIC / f"briefings-fees-{side}.json"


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
        from meeting_agent.studio import clause_policy, premise_policy

        require(
            clause_policy.RECOVER == clause_policy.paired()
            and tuple(premise_policy.GAPS) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


@contextmanager
def arm(mode):
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "previous", "balanced", "strict", "traced", "current", "delivery"),
            "unknown arm",
        )
        yield
        return
    from meeting_agent.studio import clause_policy, premise_policy, relation_witness

    require(clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER, "wrong initial study profile")
    with ExitStack() as stack:
        enter = stack.enter_context
        if mode in ARMS:
            enter(patch.object(clause_policy, "GUARD", mode))
        elif mode in SUPPORT:
            # Hold the prior review, localized proof and recovery checks
            # constant. Only the new hold threshold becomes uniform.
            enter(patch.object(premise_policy, "limit", lambda _: SUPPORT[mode]))
            enter(patch.dict(premise_policy.GAPS, {ARMS[0]: 0.0}))
            enter(patch.object(premise_policy, "needed", lambda *_: True))
        elif mode == "no_further":
            enter(patch.object(premise_policy, "escalation", lambda *_: False))
        elif mode == "no_appeal":
            enter(patch.object(premise_policy, "reconsider", lambda *_: None))
        elif mode == "no_witness":
            enter(patch.object(relation_witness, "find", lambda *_: None))
        else:
            # Prior controls modify only the designated earlier checks.
            # All policies still see the deterministic binding tests.
            with patch.object(clause_policy, "GUARD", prior.ARMS[0]):
                enter(prior.arm(mode))
            if mode == "exhaustive":
                enter(patch.object(premise_policy, "needed", lambda *_: True))
            if mode in (*FIXED, *THRESHOLDS, "fixed_both", "base_only", "no_router"):
                enter(patch.object(premise_policy, "escalation", lambda *_: False))
        yield


def routing(side):
    return PUBLIC / f"briefings-profile-{side}.json"


@contextmanager
def meter(side, values, local, extra):
    with prior.meter(side, values, local, extra):
        if side not in ("candidate", "delivery"):
            yield
            return
        from meeting_agent.studio import premise_map, premise_policy, relation_witness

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
                count(premise_map, "compare", "maps"),
                count(premise_policy, "score", "new_scores"),
                count(premise_policy, "reconsider", "appeal_tests"),
                count(relation_witness, "find", "bindings"),
                count(premise_policy, "adjudicate", "asked_scores"),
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
            from scripts.public_eval import briefings_wire

            with briefings_wire.study():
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
