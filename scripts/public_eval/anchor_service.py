"""Full request replay from isolated product snapshots, including fixed-cutoff comparisons."""

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard, intelligence
from scripts.public_eval import clause_service as runner
from scripts.public_eval import link_legacy
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = link_legacy.DATA / "anchor-v1"
LOCK = PUBLIC / "anchor-freeze.json"
GRADE = PUBLIC / "anchor-readings.json"
RAW = HOME / "paired-probes.json"
INDEX = PUBLIC / "anchor-probes.json"
PANELS = {"1.56.0": "old", "1.68.0": "previous", "1.69.0": "candidate", "1.70.0": "delivery"}
ARMS = ("aligned", "guarded", "only_proofs")
MODES = {
    "old": ("old",),
    "previous": ("previous", "balanced", "strict"),
    "candidate": (*ARMS, "uniform", "uniform_high", "new_strict"),
    "delivery": ("delivery",),
}
FILES = (
    "assertion_join",
    "assertion_paths",
    "assertion_proofs",
    "assertion_router",
    "assertion_weights",
    "clause_policy",
    "claim_guard",
    "intelligence",
)


def target(side):
    return PUBLIC / f"anchor-run-{side}.json"


def fees(side):
    return PUBLIC / f"anchor-fees-{side}.json"


def check(side):
    root = Path(claim_guard.__file__).parent
    fields = {
        "guard": sha(Path(claim_guard.__file__).read_bytes()),
        "service": sha(Path(intelligence.__file__).read_bytes()),
    }
    if side == "old":
        link_legacy.original()
    else:
        from meeting_agent.studio import clause_policy

        registry = load(LOCK)
        for name in FILES:
            if side == "previous" and name.startswith("assertion"):
                continue
            key = "src/meeting_agent/studio/" + name + ".py"
            if side == "delivery" and name == "clause_policy":
                continue
            require(
                sha((root / (name + ".py")).read_bytes())
                == (
                    registry["prior_guard"]
                    if side == "previous" and name == "clause_policy"
                    else registry["files"][key]
                ),
                "different service identity",
            )
        require(not clause_policy.RECOVER, "unregistered recovery")
        fields["switch"] = sha(Path(clause_policy.__file__).read_bytes())
    return fields


def arm(name):
    if name not in (*ARMS, "uniform", "uniform_high"):
        return nullcontext()
    from meeting_agent.studio import clause_policy

    if name in ARMS:
        return patch.object(clause_policy, "GUARD", name)
    from meeting_agent.studio import assertion_weights

    require(clause_policy.GUARD == "aligned", "frozen research arm required")
    cutoff = 2.0 if name == "uniform" else 2.6
    # Preserve the same features, exceptions, trees and original evidence.
    # Only the per-family cutoff varies.
    uniform = {k: cutoff for k in assertion_weights.CUTS["aligned"]}
    return patch.dict(assertion_weights.CUTS, {"aligned": uniform})


def controls():
    from scripts.public_eval import anchor_wire

    with anchor_wire.study(), patch.multiple(runner, HOME=HOME, GRADE=GRADE, RAW=RAW, INDEX=INDEX):
        runner.prepare_controls()


@contextmanager
def meter(side, counts):
    if side not in ("candidate", "delivery"):
        yield
        return
    from meeting_agent.studio import assertion_router

    base = runner.one
    score = assertion_router.evaluate
    extract = assertion_router.observations

    def one(row, size, mode):
        def measure(*args, **kwargs):
            counts[mode]["tree_evaluations"] += 1
            return score(*args, **kwargs)

        def trace(*args, **kwargs):
            counts[mode]["alignments"] += 1
            return extract(*args, **kwargs)

        counts[mode]["requests"] += 1
        with patch.multiple(assertion_router, evaluate=measure, observations=trace):
            return base(row, size, mode)

    with patch.object(runner, "one", one):
        yield


def replay():
    side = PANELS[__version__]
    counts = {name: Counter() for name in MODES[side]}
    with (
        patch.multiple(
            runner,
            HOME=HOME,
            LOCK=LOCK,
            GRADE=GRADE,
            PANELS=PANELS,
            MODES=MODES,
            RAW=RAW,
            INDEX=INDEX,
            target=target,
            verify=check,
            arm=arm,
        ),
        meter(side, counts),
    ):
        runner.replay()
    if side in ("candidate", "delivery"):
        save(fees(side), dict(counts=counts, actions=sha(target(side).read_bytes())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", action="store_true")
    if p.parse_args().controls:
        controls()
    else:
        replay()
