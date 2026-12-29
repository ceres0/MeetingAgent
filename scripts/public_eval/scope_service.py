"""Replay original replies under independent installed source trees. No network or generation."""

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard, intelligence
from scripts.public_eval import clause_service as engine
from scripts.public_eval import link_legacy
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = link_legacy.DATA / "scope-v1"
GRADE = PUBLIC / "scope-readings.json"
LOCK = PUBLIC / "scope-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "scope-probes.json"
PANELS = {"1.56.0": "old", "1.72.0": "previous", "1.73.0": "candidate", "1.74.0": "delivery"}
ARMS = ("contextual", "careful", "narrow")
EXTRA = ("uniform", "uniform_high", "recover_only", "new_strict")
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}
FILES = (
    "claim_guard",
    "intelligence",
    "clause_policy",
    "predicate_path",
    "predicate_weights",
    "predicate_relief",
    "predicate_pairs",
    "predicate_review",
    "support_scope",
    "support_weights",
    "support_alignment",
    "support_policy",
    "support_conflicts",
)
DISPATCH = "src/meeting_agent/studio/clause_policy.py"


def target(side):
    return PUBLIC / f"scope-run-{side}.json"


def fees(side):
    return PUBLIC / f"scope-fees-{side}.json"


def check(side):
    folder = Path(claim_guard.__file__).parent
    fields = dict(
        guard=sha(Path(claim_guard.__file__).read_bytes()),
        service=sha(Path(intelligence.__file__).read_bytes()),
    )
    if side == "old":
        link_legacy.original()
        return fields
    from meeting_agent.studio import clause_policy

    lock = load(LOCK)
    expected = lock["before_files"] if side == "previous" else lock["files"]
    for name in FILES:
        if side == "previous" and name.startswith("predicate_"):
            continue
        artifact = "src/meeting_agent/studio/" + name + ".py"
        found = sha((folder / (name + ".py")).read_bytes())
        if side == "delivery" and artifact == DISPATCH:
            require(found in lock["profiles"].values(), "unlisted default")
        else:
            require(found == expected[artifact], "unexpected installed code " + name)
    if side == "candidate":
        require(clause_policy.GUARD == ARMS[0], "research profile changed")
    require(not clause_policy.RECOVER, "unregistered numeric recovery")
    return fields | dict(switch=sha(Path(clause_policy.__file__).read_bytes()))


def arm(label):
    if label not in (*ARMS, *EXTRA[:3]):
        return nullcontext()
    from meeting_agent.studio import clause_policy, predicate_weights

    if label in ARMS:
        return patch.object(clause_policy, "GUARD", label)
    require(clause_policy.GUARD == ARMS[0], "must start in research mode")
    bound = {"uniform": 2.0, "uniform_high": 2.5, "recover_only": 1e6}[label]
    # Use the same re-checks for all policies. To isolate the contribution
    # of escalation, recover_only never adds an escalation from a score.
    return patch.dict(
        predicate_weights.CUTS, {ARMS[0]: dict.fromkeys(predicate_weights.CUTS[ARMS[0]], bound)}
    )


@contextmanager
def meter(side, counts):
    if side not in ("candidate", "delivery"):
        yield
        return
    from meeting_agent.studio import predicate_review as routing

    previous = engine.one
    original = routing.score
    align = routing.extract
    proof = routing.predicate_pairs.contrast
    old_score = routing.prior.evaluate

    def one(row, size, mode):
        def counter(k, f):
            def wrap(*args, **kwargs):
                counts[mode][k] += 1
                return f(*args, **kwargs)

            return wrap

        counts[mode]["requests"] += 1
        with (
            patch.multiple(
                routing, extract=counter("alignments", align), score=counter("scores", original)
            ),
            patch.object(routing.predicate_pairs, "contrast", counter("contrasts", proof)),
            patch.object(routing.prior, "evaluate", counter("prior_scores", old_score)),
        ):
            return previous(row, size, mode)

    with patch.object(engine, "one", one):
        yield


def run(controls):
    side = PANELS[__version__]
    counts = {k: Counter() for k in MODES[side]}
    with (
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
        patch.object(engine, "target", target),
    ):
        if controls:
            from scripts.public_eval import scope_wire as wire

            with wire.study():
                engine.prepare_controls()
            return
        with meter(side, counts):
            engine.replay()
    if side in ("candidate", "delivery"):
        save(fees(side), dict(counts=counts, actions=sha(target(side).read_bytes())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    run(p.parse_args().controls)
