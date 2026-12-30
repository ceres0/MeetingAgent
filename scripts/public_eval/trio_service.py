"""Run pinned research and delivery checkouts against the same saved responses and probe pairs.

Activation is process-local and never part of a network payload. Count inside
the selected arm, including the threshold that the scorer actually receives.
"""

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import clause_service as engine
from scripts.public_eval import link_legacy
from scripts.public_eval import turns_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = link_legacy.DATA / "trio-v1"
GRADE = PUBLIC / "trio-readings.json"
LOCK = PUBLIC / "trio-freeze.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "trio-probes.json"
DISPATCH = prior.DISPATCH
PANELS = {
    "1.56.0": "old",
    "1.76.0": "previous",
    "1.77.0": "replica",
    "1.78.0": "current",
    "1.79.0": "candidate",
    "1.80.0": "delivery",
}
ARMS = ("confirming", "tempered", "reserved")
EXTRA = ("uniform", "uniform_high", "screen_only", "recover_only", "new_strict", "exhaustive")
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "replica": prior.ARMS,
    "current": ("current",),
    "candidate": (*ARMS, *EXTRA),
    "delivery": ("delivery",),
}


def target(side):
    return PUBLIC / f"trio-run-{side}.json"


def fees(side):
    return PUBLIC / f"trio-fees-{side}.json"


def stamp(folder):
    """All Python modules under studio, including any added source."""
    return sha(
        canonical(
            {
                f.relative_to(folder).as_posix(): sha(f.read_bytes())
                for f in sorted(folder.rglob("*.py"))
                if f != folder / "clause_policy.py"
            }
        )
    )


def check(side):
    location = Path(claim_guard.__file__).parent
    manifest = load(LOCK)
    policy = location / "clause_policy.py"
    code = dict(
        studio=stamp(location),
        dispatch=sha(policy.read_bytes()) if policy.is_file() else None,
    )
    if side == "delivery":
        require(
            code["studio"] == manifest["versions"]["candidate"]["studio"]
            and code["dispatch"] in manifest["profiles"].values(),
            "changed distribution",
        )
    else:
        require(code == manifest["versions"][side], "different research tree")
    if side in ("old", "previous", "replica", "current"):
        prior.check({"replica": "candidate", "current": "delivery"}.get(side, side))
    if side in ("candidate", "delivery"):
        from meeting_agent.studio import chain_review, clause_policy

        require(
            not clause_policy.RECOVER
            and (side == "delivery" or clause_policy.GUARD == ARMS[0])
            and tuple(chain_review.RECHECK) == ARMS,
            "changed research policy",
        )
    return code


def arm(label):
    if label in (*prior.ARMS, "exhaustive"):
        return prior.arm(label)
    if label not in (*ARMS, *EXTRA):
        return nullcontext()
    from meeting_agent.studio import chain_review, clause_policy, evidence_appeal

    require(clause_policy.GUARD == ARMS[0], "wrong starting profile")
    if label in ARMS:
        return patch.object(clause_policy, "GUARD", label)
    if label == "screen_only":
        return patch.object(evidence_appeal, "reconsider", lambda *_: None)
    if label in ("uniform", "uniform_high", "recover_only"):
        threshold = {"uniform": 2.0, "uniform_high": 2.5, "recover_only": 1e6}[label]
        return patch.dict(chain_review.RECHECK, {ARMS[0]: threshold})
    # new_strict uses the request flag. Exhaustive delegates to the prior
    # forced call, with the counter already installed when the CLI enters it.
    return nullcontext()


@contextmanager
def meter(side, counts):
    if side not in ("candidate", "delivery"):
        yield
        return
    from meeting_agent.studio import (
        chain_review,
        claim_chain,
        claim_sequence,
        event_check,
        evidence_appeal,
        predicate_review,
    )

    before = engine.one
    inspect = chain_review.rank
    review = evidence_appeal.reconsider

    active = None

    def rank(local, refs, text, assessment, threshold):
        if active is None:
            return inspect(local, refs, text, assessment, threshold)
        mode, n = active
        require((threshold == -1e6) == (mode == "exhaustive"), "wrong active cutoff")
        n["ranks"] += 1
        n["forced"] += int(threshold == -1e6)
        return inspect(local, refs, text, assessment, threshold)

    def one(row, size, mode):
        nonlocal active
        n = counts[mode]
        n["requests"] += 1

        def count(label, original):
            def observe(*args, **kwargs):
                n[label] += 1
                return original(*args, **kwargs)

            return observe

        def revisit(*args):
            n["appeals"] += 1
            result = review(*args)
            if result:
                require(result[1]["route"]["action"] == "remind", "unsafe recovery")
                n["shown"] += 1
            return result

        with (
            patch.object(claim_chain, "measure", count("paths", claim_chain.measure)),
            patch.object(event_check, "contrast", count("structural", event_check.contrast)),
            patch.object(chain_review, "score", count("scores", chain_review.score)),
            (
                nullcontext()
                if mode == "screen_only"
                else patch.object(evidence_appeal, "reconsider", revisit)
            ),
            patch.object(predicate_review, "score", count("prior_scores", predicate_review.score)),
            patch.object(
                predicate_review, "extract", count("alignments", predicate_review.extract)
            ),
            patch.object(claim_sequence, "compare", count("sequences", claim_sequence.compare)),
        ):
            active = mode, n
            try:
                return before(row, size, mode)
            finally:
                active = None

    # Install before entering arm(), never overwrite its forced cutoff.
    with patch.object(engine, "one", one), patch.object(chain_review, "rank", rank):
        yield


def run(controls):
    side = PANELS[__version__]
    counts = {k: Counter() for k in MODES[side]}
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
            from scripts.public_eval import trio_wire as wire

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
