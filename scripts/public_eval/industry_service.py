"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import summit_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "industry-v1"
GRADE = PUBLIC / "industry-readings.json"
LOCK = PUBLIC / "industry-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "industry-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.83.0": "replica",
    "1.84.0": "current",
    "1.85.0": "candidate",
    "1.86.0": "delivery",
}
ARMS = ("targeted", "corroborated", "conservative_review")
THRESHOLDS = prior.THRESHOLDS
EXTRA = (
    *THRESHOLDS,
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
    "replica": ("investigate",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"industry-run-{side}.json"


def fees(side):
    return PUBLIC / f"industry-fees-{side}.json"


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
        from meeting_agent.studio import clause_policy, context_route

        require(
            clause_policy.RECOVER == clause_policy.contextual()
            and tuple(context_route.PROFILE) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


@contextmanager
def arm(mode):
    # Historical interpreters do not need the new verifier.
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "balanced", "strict", "previous", "investigate", "current", "delivery"),
            "unregistered comparison",
        )
        yield
        return
    from meeting_agent.studio import (
        byline_check,
        context_route,
        organization_check,
        qualification_review,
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
            enable(patch.object(context_route, "cut", lambda *_: THRESHOLDS[mode]))
        if mode in THRESHOLDS or mode == "no_probe":
            enable(patch.object(probe, "applicable", lambda k: False))
        if mode == "no_numeric":
            enable(patch.object(policy, "RECOVER", False))
        if mode == "no_organization":
            enable(patch.object(organization_check, "conflict", lambda *_: None))
        if mode == "no_qualifier":
            enable(patch.object(qualification_review, "revisit", lambda *_: None))
            enable(patch.object(qualification_review, "deferred", lambda *_: None))
        if mode == "old_numeric":
            enable(patch.object(separate_evidence, "independent", lambda *_: False))
        if mode == "no_byline":
            enable(patch.object(byline_check, "direct", lambda *_: None))
        if mode == "no_recovery":
            enable(patch.object(owner, "restore", lambda *_: None))
        if mode == "exhaustive":
            enable(prior.prior.arm("exhaustive"))
            enable(patch.object(probe, "needed", lambda *_: True))
        yield


# Reuse the same immutable cost counters across these versions.
meter = prior.meter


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
            from scripts.public_eval import industry_wire

            with industry_wire.study():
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
