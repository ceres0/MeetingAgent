"""Anonymous per-position evidence measurements, including non-routed statements.

Eligibility for local reconsideration is captured separately from the model
features. The grader, source group, request, action and model never enter the
scoring function. Unknown labels remain in the replay but not in the fit.
"""

import argparse
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import claim_coverage, dispute_review, exchange_check, premise_map
from scripts.public_eval import operators_history as history
from scripts.public_eval import operators_regression as registry
from scripts.public_eval.clause_service import one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.round_features import encode
from scripts.public_eval.turns_features import decode

DATA = PUBLIC / "operators-training.json"
TRACES = PUBLIC / "operators-eligibility.json"


def measure(request):
    for j, turns, refs, text, label in request.statements():
        local = exchange_check.nearby(turns, {t["id"]: i for i, t in enumerate(turns)}, refs)
        profile = premise_map.compare(local, refs, text)
        require(profile is not None, "missing bounded evidence")
        auxiliary = claim_coverage.profile(local, refs, text)
        v = auxiliary.features if auxiliary else {}
        grade, detail, _, other = label
        yield [
            [request.index, j],
            request.panel,
            int(request.key),
            grade,
            detail,
            other,
            auxiliary.concern if auxiliary else None,
            profile.values | v,
        ]


def capture():
    cohort = history.study()
    require(sha(canonical([r.description() for r in cohort])) == registry.HISTORY, "source history")
    data = dict(source=registry.HISTORY, rows=[v for r in cohort for v in measure(r)])
    result = encode(data)
    if not DATA.exists():
        with DATA.open("xb") as f:
            f.write(result)
    require(DATA.read_bytes() == result, "changed measurements")


def restore():
    history_, _ = registry.earlier()
    saved = decode(load(DATA))
    require(saved["source"] == registry.HISTORY, "wrong historical sample")
    expected = [
        ([i, j], h["panel"], int(h["group"]), g, d, o)
        for i, h in enumerate(history_)
        for j, (g, d, _, o) in enumerate(h["observed"])
    ]
    data = saved["rows"]
    require(len(data) == len(expected) == 4889, "missing history")
    for row, original in zip(data, expected, strict=True):
        why, f = row[-2:]
        require(
            tuple(row[:-2]) == original
            and why in (None, "", "voice", "question", "subject", "outside", "link")
            and (why is None or "match_length" in f)
            and "parts" in f
            and all(type(v) is float and isfinite(v) and 0 < v <= 1 for v in f.values()),
            "invalid decision feature",
        )
    return data


CODES = {
    "means": "m",
    "avoid": "n",
    "scope": "s",
    "signed": "a",
    "exchange_condition": "c",
    "exchange_join": "j",
    "exchange_credit": "q",
}


def trace(request):
    """Record actual access after the hard checks, before the new model sees the case."""
    if not request.labels and request.panel in history.PAST[:3]:
        return ["excluded", []], ""
    active = {}
    original = dispute_review.permit
    tested = dispute_review.choose

    def inspect(local, refs, text, issue, form, mode):
        key = (text.strip(), tuple(sorted(refs)))

        def hit(item, level):
            flag = CODES[item.form]
            require(active.setdefault(key, flag) == flag, "different path for repeated input")
            return tested(item, level)

        with patch.object(dispute_review, "choose", hit):
            return original(local, refs, text, issue, form, mode)

    with patch.object(dispute_review, "permit", inspect):
        answer = one(request.row, len(request.labels), "daily")
    return answer, "".join(
        active.get((text.strip(), tuple(sorted(refs))), ".")
        for _, _, refs, text, _ in request.statements()
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        capture()
    rows = restore()
    print(len(rows), sum(row[3] != "U" for row in rows), "positions and known labels")
