"""Development only: the first two archives and a leave-one-mechanism-out replay."""

from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from meeting_agent.studio import claim_witness as test
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import run
from scripts.public_eval.link_features import groups
from scripts.public_eval.semantic_runner import save

DEST = PUBLIC / "witness-development.json"


def evaluate(rows, mode):
    with ExitStack() as local:
        if mode == "previous":
            local.enter_context(patch.object(claim_guard, "RECHECK_SUPPORT", False))
        elif mode == "safe":
            local.enter_context(patch.object(claim_guard, "REQUIRE_WITNESS", False))
        elif mode == "without_relations":
            local.enter_context(patch.object(test.Witness, "relations", return_value=()))
        elif mode == "without_roles":
            local.enter_context(patch.object(test.Witness, "authorship", return_value=iter(())))
        elif mode != "candidate":
            raise ValueError(mode)
        result = Counter()
        for label, detail, row in rows:
            value = run(row)
            require(not value["attempts"], "unexpected local inference")
            stopped = value["decision"] in ("stop", "invalid")
            result["false"] += label == "A" and stopped
            result["miss"] += label != "A" and not stopped
            result["owner_miss"] += label == "T" and not stopped
            result["relation_miss"] += label == "C" and not stopped
            result["known_implicit_miss"] += detail == "暗因" and not stopped
        return dict(result)


if __name__ == "__main__":
    require(__version__ == "1.65.0", "use frozen version")
    cases = [(tag, detail, item) for _, _, item, tag, _, detail in groups()]
    modes = ("previous", "safe", "without_roles", "without_relations", "candidate")
    scores = {m: evaluate(cases, m) for m in modes}
    info = {
        "labels": dict(Counter(a for a, _, _ in cases)),
        "implicit_with_subtype": sum(t == "暗因" for _, t, _ in cases),
        "input": sha(canonical(cases)),
        "observations": len(cases),
        "scores": scores,
    }
    save(DEST, info)
    print(info)
