"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import briefings_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "operators-v1"
GRADE = PUBLIC / "operators-readings.json"
LOCK = PUBLIC / "operators-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "operators-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.91.0": "replica",
    "1.92.0": "current",
    "1.93.0": "candidate",
    "1.94.0": "delivery",
}
ARMS = ("reconciled", "considered", "guarded_review")
THRESHOLDS = prior.THRESHOLDS
FIXED = prior.FIXED
SUPPORT = prior.SUPPORT
REOPEN = {"cautious_fixed": 0.0, "mid_fixed": 0.5, "wide_fixed": 1.0}
CHALLENGE = (*REOPEN, "keep_stops", "no_grammar", "no_direct", "no_context_gate")
EXTRA = (
    *FIXED,
    *SUPPORT,
    *CHALLENGE,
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
    "replica": ("compared",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"operators-run-{side}.json"


def fees(side):
    return PUBLIC / f"operators-fees-{side}.json"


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
        from meeting_agent.studio import clause_policy, dispute_review

        require(
            clause_policy.RECOVER == clause_policy.paired()
            and tuple(dispute_review.LEVELS) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


@contextmanager
def arm(mode):
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "previous", "balanced", "strict", "compared", "current", "delivery"),
            "unknown arm",
        )
        yield
        return
    from meeting_agent.studio import clause_policy, dispute_review, role_dispute

    require(clause_policy.GUARD == ARMS[0] and clause_policy.RECOVER, "wrong initial profile")
    with ExitStack() as stack:
        enter = stack.enter_context
        if mode in ARMS:
            enter(patch.object(clause_policy, "GUARD", mode))
        elif mode in REOPEN:
            # Same hard criteria, same statements and source positions.
            # Only the last threshold becomes uniform.
            enter(patch.object(dispute_review, "needed", lambda *_: True))
            enter(
                patch.object(
                    dispute_review, "decision", lambda item, level, score: score <= REOPEN[mode]
                )
            )
        elif mode == "keep_stops":
            enter(patch.object(dispute_review, "permit", lambda *_: None))
        elif mode == "no_grammar":
            enter(patch.object(dispute_review, "revisit", lambda *_: None))
        elif mode == "no_direct":
            enter(patch.object(role_dispute, "dispute", lambda *_: None))
        elif mode == "no_context_gate":
            # Rank all candidates which survive the hard conflicts, but do
            # not use a variable threshold at the final step.
            enter(patch.object(dispute_review, "needed", lambda *_: True))
            enter(
                patch.object(dispute_review, "decision", lambda item, level, score: score <= 1.50)
            )
        else:
            with patch.object(clause_policy, "GUARD", prior.ARMS[0]):
                enter(prior.arm(mode))
            if mode in ("no_numeric", "old_numeric", "no_recovery", "new_strict", "exhaustive"):
                enter(patch.object(clause_policy, "GUARD", ARMS[0]))
            if mode == "exhaustive":
                enter(patch.object(dispute_review, "needed", lambda *_: True))
        yield


def routing(side):
    return PUBLIC / f"operators-profile-{side}.json"


@contextmanager
def meter(side, values, local, extra):
    with prior.meter(side, values, local, extra):
        if side not in ("candidate", "delivery"):
            yield
            return
        from meeting_agent.studio import dispute_review

        original = engine.one

        def one(row, n, mode):
            counts = extra[mode]

            def count(name, label):
                fn = getattr(dispute_review, name)

                def wrap(*a, **kw):
                    counts[label] += 1
                    out = fn(*a, **kw)
                    if label == "eligible" and out:
                        counts["reopened"] += 1
                    return out

                return patch.object(dispute_review, name, wrap)

            # Never count an ablation stub as an implementation execution.
            # Only these three functions are instrumented. None is disabled.
            with count("read", "inspected"), count("choose", "eligible"), count("margin", "scored"):
                return original(row, n, mode)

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
            from scripts.public_eval import operators_wire

            with operators_wire.study():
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
