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

HOME = link_legacy.DATA / "turns-v1"
GRADE = PUBLIC / "turns-readings.json"
LOCK = PUBLIC / "turns-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "turns-probes.json"
PANELS = {"1.56.0": "old", "1.76.0": "previous", "1.77.0": "candidate", "1.78.0": "delivery"}
ARMS = ("linked", "guarded", "sparse")
EXTRA = ("uniform", "uniform_high", "recover_only", "new_strict", "exhaustive")
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}
ADDED = (
    "claim_chain",
    "chain_weights",
    "chain_review",
    "chain_relief",
    "event_roles",
    "event_links",
    "event_check",
)
FILES = ADDED + (
    "claim_sequence",
    "claim_resolution",
    "claim_limits",
    "claim_edits",
    "resolution_weights",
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
    return PUBLIC / f"turns-run-{side}.json"


def fees(side):
    return PUBLIC / f"turns-fees-{side}.json"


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
        if side == "previous" and name in ADDED:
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
    if label == "exhaustive":
        from meeting_agent.studio import chain_review

        original = chain_review.rank
        return patch.object(
            chain_review,
            "rank",
            lambda local, refs, text, assessment, threshold: original(
                local, refs, text, assessment, -1e6
            ),
        )
    if label not in (*ARMS, *EXTRA[:3]):
        return nullcontext()
    from meeting_agent.studio import chain_weights, clause_policy

    if label in ARMS:
        return patch.object(clause_policy, "GUARD", label)
    require(clause_policy.GUARD == ARMS[0], "must start in research mode")
    bound = {"uniform": 2.0, "uniform_high": 2.5, "recover_only": 1e6}[label]
    # Use the same re-checks for all policies. To isolate the contribution
    # of escalation, recover_only never adds an escalation from a score.
    return patch.dict(
        chain_weights.CUTS, {ARMS[0]: dict.fromkeys(chain_weights.CUTS[ARMS[0]], bound)}
    )


@contextmanager
def meter(side, counts):
    if side not in ("candidate", "delivery"):
        yield
        return
    from meeting_agent.studio import chain_review, claim_chain, claim_sequence, event_check
    from meeting_agent.studio import claim_resolution as decision

    before = engine.one
    classifier = chain_review.score
    path = claim_chain.measure
    structural = event_check.contrast
    ranks = chain_review.rank
    earlier = decision.prior.score
    compare = claim_sequence.compare
    prior_extract = decision.prior.extract

    def one(row, size, mode):
        counts[mode]["requests"] += 1

        def counter(k, f):
            def wrapper(*args, **kwargs):
                counts[mode][k] += 1
                return f(*args, **kwargs)

            return wrapper

        with (
            patch.object(claim_chain, "measure", counter("paths", path)),
            patch.object(event_check, "contrast", counter("structural", structural)),
            patch.object(chain_review, "rank", counter("ranks", ranks)),
            patch.object(chain_review, "score", counter("scores", classifier)),
            patch.object(decision.prior, "score", counter("prior_scores", earlier)),
            patch.object(decision.prior, "extract", counter("alignments", prior_extract)),
            patch.object(claim_sequence, "compare", counter("sequences", compare)),
        ):
            return before(row, size, mode)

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
            from scripts.public_eval import turns_wire as wire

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
