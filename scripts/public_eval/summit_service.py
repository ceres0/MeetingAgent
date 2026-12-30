"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import executive_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "summit-v1"
GRADE = PUBLIC / "summit-readings.json"
LOCK = PUBLIC / "summit-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "summit-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.81.0": "replica",
    "1.82.0": "current",
    "1.83.0": "candidate",
    "1.84.0": "delivery",
}
ARMS = ("investigate", "corroborate", "precise_review")
THRESHOLDS = prior.THRESHOLDS
EXTRA = (
    *THRESHOLDS,
    "no_probe",
    "no_byline",
    "old_numeric",
    "no_numeric",
    "no_recovery",
    "new_strict",
    "exhaustive",
)
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "replica": ("attributed",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"summit-run-{side}.json"


def fees(side):
    return PUBLIC / f"summit-fees-{side}.json"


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
        from meeting_agent.studio import clause_policy, probe_policy

        require(
            clause_policy.RECOVER == clause_policy.probed()
            and tuple(probe_policy.PROFILE) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


@contextmanager
def arm(mode):
    # Historical interpreters do not need the new verifier.
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "balanced", "strict", "previous", "attributed", "current", "delivery"),
            "unregistered comparison",
        )
        yield
        return
    from meeting_agent.studio import (
        byline_check,
        separate_evidence,
    )
    from meeting_agent.studio import (
        clause_policy as policy,
    )
    from meeting_agent.studio import (
        ownership_review as owner,
    )
    from meeting_agent.studio import (
        probe_policy as probe,
    )

    require(policy.GUARD == ARMS[0] and policy.RECOVER, "research flag missing")
    with ExitStack() as contexts:
        enable = contexts.enter_context
        if mode in ARMS:
            enable(patch.object(policy, "GUARD", mode))
        if mode in THRESHOLDS:
            enable(patch.object(owner, "cut", lambda *_: THRESHOLDS[mode]))
        if mode in THRESHOLDS or mode == "no_probe":
            enable(patch.object(probe, "applicable", lambda k: False))
        if mode == "no_numeric":
            enable(patch.object(policy, "RECOVER", False))
        if mode == "old_numeric":
            enable(patch.object(separate_evidence, "independent", lambda *_: False))
        if mode == "no_byline":
            enable(patch.object(byline_check, "direct", lambda *_: None))
        if mode == "no_recovery":
            enable(patch.object(owner, "restore", lambda *_: None))
        if mode == "exhaustive":
            enable(prior.arm("exhaustive"))
            enable(patch.object(probe, "needed", lambda *_: True))
        yield


@contextmanager
def meter(side, values):
    with prior.meter(side, values):
        if side not in ("candidate", "delivery"):
            yield
            return
        from meeting_agent.studio import byline_check, probe_policy, separate_evidence

        before = engine.one

        def one(row, n, mode):
            counts = values[mode]

            def track(target, name, key):
                saved = getattr(target, name)

                def record(*args, **kwargs):
                    counts[key] += 1
                    result = saved(*args, **kwargs)
                    if result:
                        counts[key + "_hit"] += 1
                    return result

                return patch.object(target, name, record)

            with ExitStack() as stack:
                stack.enter_context(track(probe_policy, "read", "probes"))
                stack.enter_context(track(probe_policy, "applicable", "routes"))
                if mode != "no_byline":
                    stack.enter_context(track(byline_check, "direct", "bylines"))
                if mode != "old_numeric":
                    stack.enter_context(track(separate_evidence, "independent", "single"))
                return before(row, n, mode)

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
            from scripts.public_eval import summit_wire

            with summit_wire.study():
                engine.prepare_controls()
            return
        values = {k: Counter() for k in MODES[side]}
        with meter(side, values):
            engine.replay()
    if side in ("candidate", "delivery"):
        save(fees(side), dict(counts=values, actions=sha(target(side).read_bytes())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    run(p.parse_args().controls)
