"""Reference margins on closed cohorts. Trigger the added check only if it can matter."""

import argparse
import json
from unittest.mock import patch

from scripts.public_eval import clause_service
from scripts.public_eval import summit_observations as measures
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "summit-reference.json"


def capture():
    from meeting_agent.studio import chain_review, clause_policy, predicate_review

    cases = measures.summit_history.study()
    expected = measures.reference()["test"]
    original = chain_review.rank
    observations = {}

    def seen(local, refs, text, assessment, threshold):
        score = original(local, refs, text, assessment, -1e6)
        for j, item in enumerate(items):
            if item["text"] == text and set(item["refs"]) == set(refs):
                v = [
                    predicate_review.route(assessment.values, assessment.topic),
                    round(threshold * 1000),
                    round(score * 1000000) if score is not None else None,
                ]
                require(observations.setdefault((i, j), v) == v, "inconsistent repeated rating")
        return score

    with (
        patch.multiple(clause_policy, GUARD="attributed", RECOVER=True),
        patch.object(chain_review, "rank", seen),
    ):
        for i, r in enumerate(cases):
            if not r.labels:
                continue
            items = json.loads(r.row["raw"])["items"]
            require(
                clause_service.one(r.row, len(r.labels), "daily") == expected[i],
                "different historic decision",
            )
    return dict(
        history=measures.HISTORY,
        data=sha(measures.DATA.read_bytes()),
        ranks=[[*loc, *v] for loc, v in sorted(observations.items())],
    )


def read(rows):
    from meeting_agent.studio import predicate_review

    table = load(OUT)
    require(
        table["history"] == measures.HISTORY and table["data"] == sha(measures.DATA.read_bytes()),
        "changed registration",
    )
    outcomes = measures.reference()["test"]
    last = (-1, -1)
    values = {}
    for i, j, kind, threshold, score in table["ranks"]:
        require(
            type(i) is int
            and type(j) is int
            and 0 <= i < len(outcomes)
            and 0 <= j < len(outcomes[i][1])
            and last < (i, j)
            and kind in predicate_review.FAMILIES
            and threshold in (850, 1000, 1250, 2500)
            and (score is None or type(score) is int and abs(score) < 100_000_000),
            "invalid baseline",
        )
        last = (i, j)
        if score is not None:
            require(
                score >= 1000 * threshold - 1
                if outcomes[i][1][j] == 1
                else score <= 1000 * threshold + 1,
                "changed reference threshold",
            )
            values[last] = kind, threshold / 1000, score / 1000000
    return [values.get(tuple(r[0])) for r in rows]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        result = capture()
        if not OUT.exists():
            save(OUT, result)
        require(result == load(OUT), "changed reference")
    print(sum(v is not None for v in read(measures.restore())), "graded aligned comparisons")
