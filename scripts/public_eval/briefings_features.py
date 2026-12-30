"""Anonymous per-position evidence measurements, including non-routed statements.

Eligibility for the two local decisions is captured separately from the model
features. The grader, source group, request, action and model never enter the
scoring function. Unknown labels remain in the replay but not in the fit.
"""

import argparse
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import exchange_check, premise_map, premise_policy
from scripts.public_eval import briefings_history as history
from scripts.public_eval import briefings_regression as registry
from scripts.public_eval.clause_service import one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.round_features import encode
from scripts.public_eval.turns_features import decode

DATA = PUBLIC / "briefings-training.json"
TRACES = PUBLIC / "briefings-eligibility.json"


def measure(request):
    for j, turns, refs, text, label in request.statements():
        local = exchange_check.nearby(turns, {t["id"]: i for i, t in enumerate(turns)}, refs)
        profile = premise_map.compare(local, refs, text)
        require(profile is not None, "missing bounded evidence")
        grade, detail, _, other = label
        yield [
            [request.index, j],
            request.panel,
            int(request.key),
            grade,
            detail,
            other,
            profile.issue,
            profile.values,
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
    require(len(data) == len(expected) == 4685, "missing history")
    for row, original in zip(data, expected, strict=True):
        why, f = row[-2:]
        require(
            tuple(row[:-2]) == original
            and (not why or why in premise_policy.EXPLAIN)
            and (not why or f.get("site_" + why) == 1.0)
            and "parts" in f
            and all(type(v) is float and isfinite(v) and 0 < v <= 1 for v in f.values()),
            "invalid decision feature",
        )
    return data


def trace(request):
    """Which positions actually reached the supplemental decision, before scoring?"""
    if not request.labels and request.panel in history.PAST[:3]:
        return ["excluded", []], ""
    active = {}
    mapped = {}
    compare = premise_map.compare
    adjudicate = premise_policy.adjudicate

    def inspect(local, refs, text):
        result = compare(local, refs, text)
        if result:
            mapped[id(result)] = (result, (text.strip(), tuple(sorted(refs))))
        return result

    def choose(profile, kind, delta):
        key = mapped[id(profile)][1]
        flag = "a" if kind == "appeal" else "h"
        require(active.setdefault(key, flag) == flag, "duplicate decision")
        return adjudicate(profile, kind, delta)

    with (
        patch.object(premise_map, "compare", inspect),
        patch.object(premise_policy, "adjudicate", choose),
    ):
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
    print(len(rows), sum(row[3] != "U" for row in rows), "positions and supervised judgments")
