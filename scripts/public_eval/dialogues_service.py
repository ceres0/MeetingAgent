"""Run a single version against identical first answers, counting actual checks."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import industry_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = prior.HOME.parent / "dialogues-v1"
GRADE = PUBLIC / "dialogues-readings.json"
LOCK = PUBLIC / "dialogues-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "dialogues-probes.json"
DISPATCH = prior.DISPATCH
engine = prior.engine
stamp = prior.stamp
PANELS = {
    "1.56.0": "old",
    "1.78.0": "previous",
    "1.85.0": "replica",
    "1.86.0": "current",
    "1.87.0": "candidate",
    "1.88.0": "delivery",
}
ARMS = ("grounded", "corroborated_topic", "cautious_topic")
THRESHOLDS = prior.THRESHOLDS
EXTRA = (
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
    "replica": ("targeted",),
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"dialogues-run-{side}.json"


def fees(side):
    return PUBLIC / f"dialogues-fees-{side}.json"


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
        from meeting_agent.studio import clause_policy, topic_router

        require(
            clause_policy.RECOVER == clause_policy.guided()
            and tuple(topic_router.PROFILE) == ARMS
            and (side == "delivery" or clause_policy.GUARD == ARMS[0]),
            "wrong settings",
        )
    return actual


def joint_rank(raw, focus, margin):
    """Keep the same minimum required by the adaptive evidence path."""
    if raw is None or raw < 0.25 or not focus or focus == "item":
        return raw
    return max(raw, margin)


def fixed_review(local, refs, text, existing, *, mode, strict, kind, assessment, rank, gap):
    from meeting_agent.studio import predicate_review, probe_policy, topic_router

    # The same two earlier views and the additional learned margin, on
    # every routed item. No issue-dependent cutoff or threshold shifts.
    require(not probe_policy.applicable(kind), "adaptive discount on fixed arm")
    score = rank(local, refs, text, assessment, probe_policy.LOWEST)
    probe = topic_router.inspect(local, refs, text)
    joint = joint_rank(score, probe[0].focus, probe[1]) if probe else score
    if joint is None:
        return existing
    if joint >= 1.25:
        if joint > score:
            return topic_router.explain(probe[0].focus, probe[0], strict)
        return predicate_review.locating(kind, assessment.points, strict, "withhold")
    if joint >= 1.25 - gap and not existing:
        return predicate_review.locating(kind, assessment.points, strict, "remind")
    return existing


@contextmanager
def arm(mode):
    # Historical interpreters do not need the new verifier.
    if mode not in (*ARMS, *EXTRA):
        require(
            mode in ("old", "balanced", "strict", "previous", "targeted", "current", "delivery"),
            "unregistered comparison",
        )
        yield
        return
    from meeting_agent.studio import (
        byline_check,
        context_route,
        isolated_proof,
        organization_check,
        qualification_review,
        separate_evidence,
        speaker_context,
        topic_router,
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
        if mode in (*THRESHOLDS, "base_only"):
            enable(patch.object(topic_router, "needs_comparison", lambda *_: False))
        if mode == "fixed_both":
            enable(patch.object(topic_router, "review", fixed_review))
        if mode == "no_limit":
            from meeting_agent.studio import quantity_limit

            enable(patch.object(quantity_limit, "changed", lambda *_: None))
        if mode == "no_context":
            enable(patch.object(speaker_context, "reconsider", lambda *_: None))
        if mode in ("no_proof", "old_numeric"):
            enable(patch.object(isolated_proof, "proves", lambda *_: False))
        if mode in (*THRESHOLDS, "fixed_both", "no_probe"):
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
            enable(prior.prior.prior.arm("exhaustive"))
            enable(patch.object(topic_router, "needs_comparison", lambda *_: True))
            enable(patch.object(probe, "needed", lambda *_: True))
        yield


@contextmanager
def meter(side, values, local):
    with prior.meter(side, values):
        if side not in ("delivery", "candidate"):
            yield
            return
        from meeting_agent.studio import isolated_proof, speaker_context, topic_router

        call = engine.one

        def one(row, n, mode):
            tallies = local[mode]

            def track(module, name, key):
                original = getattr(module, name)

                def counted(*args, **kwargs):
                    tallies[key] += 1
                    result = original(*args, **kwargs)
                    if result:
                        tallies[key + "_hit"] += 1
                    return result

                return patch.object(module, name, counted)

            with (
                track(topic_router, "inspect", "topics"),
                track(speaker_context, "reconsider", "declarations"),
                track(isolated_proof, "proves", "proofs"),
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
            from scripts.public_eval import dialogues_wire

            with dialogues_wire.study():
                engine.prepare_controls()
            return
        values = {k: Counter() for k in MODES[side]}
        local = {k: Counter() for k in MODES[side]}
        with meter(side, values, local):
            engine.replay()
    if side in ("candidate", "delivery"):
        save(
            fees(side),
            dict(counts=values, comparisons=local, actions=sha(target(side).read_bytes())),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    run(p.parse_args().controls)
