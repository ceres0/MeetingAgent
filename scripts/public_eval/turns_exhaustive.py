"""Repair only the measurement of the second view in the eleventh study.

The original meter wrapped a saved rank function inside an arm that had
already selected exhaustive evaluation. That shadowed the control for natural
answers. Observe the effective threshold *inside* the arm instead. Keep every
old decision, time and counter receipt unchanged. No model is invoked here.
"""

import argparse
from collections import Counter
from unittest.mock import patch

from scripts.public_eval import turns_service as service
from scripts.public_eval import turns_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "turns-exhaustive.json"
BASE = service.ARMS[0]
MODES = (BASE, "exhaustive")


def capture():
    from meeting_agent.studio import chain_review, claim_sequence

    service.check("candidate")
    reference = load(service.target("candidate"))
    pack = load(wire.PACK)
    grade = load(wire.GRADE)
    require(reference["pack"] == sha(canonical(pack)) == grade["pack"], "different answers")
    original = chain_review.rank
    compare = claim_sequence.compare

    def measure(arm):
        counts = Counter()
        measurements = []
        responses = []

        def rank(local, refs, text, assessment, threshold):
            require((threshold == -1e6) == (arm == "exhaustive"), "ineffective control")
            counts["ranks"] += 1
            counts["forced"] += int(threshold == -1e6)
            return original(local, refs, text, assessment, threshold)

        def detail(*args, **kwargs):
            counts["sequences"] += 1
            return compare(*args, **kwargs)

        # The exhaustive arm must capture the instrumented inner function.
        with (
            patch.object(chain_review, "rank", rank),
            patch.object(claim_sequence, "compare", detail),
            service.arm(arm),
        ):
            for row, (_, positions) in zip(pack["rows"], grade["requests"], strict=True):
                counts.clear()
                responses.append(service.engine.one(row, len(positions), arm))
                measurements.append([counts[k] for k in ("ranks", "forced", "sequences")])
        require(responses == reference["results"][arm]["actions"], "action mismatch")
        return dict(actions=sha(canonical(responses)), rows=measurements)

    return {k: measure(k) for k in MODES}


def summarize(observed):
    reference = load(service.target("candidate"))
    old = load(service.fees("candidate"))
    review = load(wire.GRADE)
    require(
        set(observed) == set(MODES)
        and old["actions"] == sha(service.target("candidate").read_bytes()),
        "unpaired arms",
    )
    counts = {}
    for arm in MODES:
        rec = reference["results"][arm]
        checks = observed[arm]
        require(
            sha(canonical(rec["actions"])) == checks["actions"]
            and rec["calls"] == len(checks["rows"]) == len(review["requests"]),
            "wrong comparison",
        )
        for (r, f, n), (_, slots) in zip(checks["rows"], review["requests"], strict=True):
            require(
                all(type(v) is int for v in (r, f, n))
                and 0 <= n <= r <= len(slots)
                and f == (r if arm == "exhaustive" else 0)
                and (arm != "exhaustive" or n == r),
                "ineffective forced ranking",
            )
        totals = list(map(sum, zip(*checks["rows"], strict=True)))
        require(totals[0] == old["counts"][arm]["ranks"], "different routing opportunities")
        if arm == BASE:
            require(totals[2] == old["counts"][BASE]["sequences"], "normal execution drift")
        counts[arm] = dict(zip(("ranks", "forced", "sequences"), totals, strict=True))
    main, slow = (observed[k] for k in MODES)
    require(
        main["actions"] == slow["actions"]
        and all(
            a[0] == b[0] and a[2] <= b[2] for a, b in zip(main["rows"], slow["rows"], strict=True)
        ),
        "unpaired calls or changed decision",
    )
    return dict(
        candidate=old["actions"],
        metrics=sha(service.fees("candidate").read_bytes()),
        grades=sha(wire.GRADE.read_bytes()),
        observed=observed,
        counts=counts,
        saved=counts["exhaustive"]["sequences"] - counts[BASE]["sequences"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, summarize(capture()))
    result = load(OUT)
    require(result == summarize(result["observed"]), "changed counts")
    print(result["counts"], result["saved"])
