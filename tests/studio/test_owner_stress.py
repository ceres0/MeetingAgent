"""Check the extremal paired rates against all assignments of disputed labels."""

from itertools import product

import pytest

from scripts.public_eval.owner_stress import bounds, jackknife


def row(label, second, change, key=0):
    return dict(
        label=label,
        other=second,
        key=key,
        base="stop" if change < 0 else "pass",
        candidate="stop" if change > 0 else "pass",
    )


@pytest.mark.parametrize("label", ("A", "R"))
@pytest.mark.parametrize("uncertain", (True, False))
def test_paired_margin_is_extreme_over_valid_denominators(label, uncertain):
    panel = [
        row("X", "X", 1),
        row("A", "A", 1),
        row("R", "R", -1),
        row("A", "R", 1),
        row("A", "R", 0),
        row("R", "A", -1),
        row("U", "A", 1),
    ]
    possible = [1, 0, -1] + ([1] if uncertain else [])
    fixed = 1 if label == "A" else -1
    results = [
        (fixed + sum(x * y for x, y in zip(possible, use, strict=True))) * 100 / (1 + sum(use))
        for use in product((0, 1), repeat=len(possible))
    ]
    bound = bounds(panel, "base", label, uncertain)
    assert bound["pp"] == [round(min(results), 4), round(max(results), 4)]
    assert bound["free"] == len(possible)
    assert bound["fixed"] == 1


def test_sensitivity_has_no_implicit_safe_default_for_missing_denominators():
    assert bounds([row("X", "X", 1)], "base", "A")["pp"] == [None, None]
    assert bounds([row("A", "R", -1)], "base", "R")["pp"] == [-100, -100]
    assert "evaluable" not in jackknife([row("A", "A", 1), row("R", "R", 1)], "base")


def test_removing_a_meeting_removes_all_its_generated_answers():
    panel = [row("R", "R", 1), row("R", "R", 1), row("A", "A", 1)]
    panel += [row("R", "R", 0, 1), row("A", "A", 0, 1), row("U", "A", 1, 2)]
    got = jackknife(panel, "base")
    assert got["groups"] == got["evaluable"] == 3
    assert got["net_fewer_misses"] == {"2": 2, "0": 1}
    assert got["within_budget"] == 1
    assert got["miss_reduced"] == 2


def test_release_preserves_each_action_not_only_the_count():
    from scripts.public_eval.owner_retention import compare

    lines = [{"label": "R", "grade": "T"}, {"label": "R", "grade": "T"}]
    assert compare(lines, [[1, 1], [0, 2]], "prior") == {"T": 1}
    for trial in ([[0, 1], [1, 0]], [[2, 0], [1, 1]], [[1, 1], [2, False]]):
        with pytest.raises(ValueError):
            compare(lines, trial, "prior")
    with pytest.raises(ValueError):
        compare(lines, [[1, 1]], "prior")
