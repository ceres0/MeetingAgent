"""The two rounds have different denominators and different generated answers."""

import pytest

from scripts.public_eval.panelists_report import request, within
from scripts.public_eval.panelists_votes import label


def test_inclusive_two_points_with_unequal_denominators():
    ref = dict(supported=25, blocked=1)
    assert within(dict(supported=50, blocked=3), ref)
    assert not within(dict(supported=49, blocked=3), ref)
    assert not within(dict(supported=0, blocked=0), ref)
    assert not within(ref, dict(supported=0, blocked=0))


@pytest.mark.parametrize(
    "votes,main,paired",
    [
        (["A1", "A2", "A3"], "A3", "A3"),
        (["A1", "S0", "S0"], "S0", "U0"),
        (["B0", "C0", "P0"], "C0", "C0"),
        (["C0", "S0", "O0"], "O0", "O0"),
        (["A0", "U0", "O0"], "U0", "U0"),
        (["P0", "A1", "A0"], "A0", "A0"),
    ],
)
def test_independent_category_and_key_fact_votes(votes, main, paired):
    assert label(votes) == main
    assert label(votes, True) == paired


def test_risk_with_advice_and_collateral_numeric_rejection():
    grades = ["A1", "A1", "B0"]
    ids = [0, 1, 2]
    seen = request(ids, ["ok", [0, 0, 2]], grades, [12] * 3)
    assert seen["unsafe"] == seen["actor_miss"] == seen["cause_miss"] == seen["points"] == 1
    assert seen["useful"] == 0
    lost = request(ids, ["unverified_quantity", [1] * 3], grades, [12] * 3)
    assert lost["supported"] == lost["blocked"] == 2
    assert lost["miss"] == lost["points"] == lost["useful"] == 0
    assert lost["failed"] == 1


def test_zero_supported_items_fail_the_limit_without_crashing():
    from scripts.public_eval.panelists_report import passes, totals

    none = totals([request([], ["empty", []], [], [])])
    assert none["supported"] == none["blocked"] == none["risk"] == 0
    assert not passes(none, none, none)["contemporary"]
