"""Cross-run decisions are immutable and disagreements remain first-class outcomes."""

from copy import deepcopy

import pytest

from scripts.public_eval import balance_consistency as second
from scripts.public_eval import (
    balance_fit,
    balance_ledger,
    balance_regression,
)
from scripts.public_eval import (
    balance_gate as gate,
)
from scripts.public_eval.enterprise_archive import load
from tests.studio.test_anchor_protocol import score


def inputs():
    rows = {m: score(5, 25, 9, 9) if m in gate.BASES else score(7, 19, 8, 7) for m in gate.METHODS}
    yields = {
        m: dict(requests=100, risk_visible=15, only_supported_and_useful=40) for m in gate.METHODS
    }
    calls = {m: dict(calls=100, additional=0, inferences=0) for m in gate.METHODS}
    history = {
        m: {
            k: dict(
                budget_previous=True,
                budget_long=True,
                no_extra_misses=True,
                no_extra_exposed=True,
                usable=True,
            )
            for k in balance_regression.PANELS
        }
        for m in gate.ARMS
    }
    return rows, yields, deepcopy(rows), calls, history


def test_drop_one_candidate_at_a_time_and_respect_the_long_run_limit():
    args = inputs()
    assert gate.decide(*args)[1] == "adaptive"
    args[0]["adaptive"]["false"] += 1
    assert gate.decide(*args)[1] == "prudent"
    args[-1]["prudent"]["seventh_single"]["budget_long"] = False
    assert gate.decide(*args)[1] == "precise"
    args[2]["old"]["false"] -= 1
    assert gate.decide(*args)[1] == "previous"
    del args[2]["balanced"]
    with pytest.raises(ValueError):
        gate.decide(*args)


def test_upper_budget_also_applies_to_the_two_readers_and_the_number_of_requests():
    object_ = inputs()
    object_[3]["adaptive"]["calls"] += 1
    object_[2]["prudent"]["false"] += 1
    object_[1]["precise"]["only_supported_and_useful"] -= 3
    assert gate.decide(*object_)[1] == "previous"


def test_earlier_threshold_can_reject_but_never_overrule_the_hard_stop():
    status = dict.fromkeys(gate.METHODS, "ok")
    row = dict.fromkeys(gate.METHODS, "pass")
    records = [status | {"statements": [row]}]
    balance_ledger.decisions(records, None)
    row["prudent"] = "stop"
    with pytest.raises(ValueError):
        balance_ledger.decisions(records, None)
    row["adaptive"] = "stop"
    balance_ledger.decisions(records, None)
    row["recover_only"] = "stop"
    with pytest.raises(ValueError):
        balance_ledger.decisions(records, None)


def test_transfer_reports_do_not_confuse_additional_with_net_safety():
    observed = balance_regression.calculate()
    assert observed == load(balance_regression.OUT)
    assert len(observed["scores"]) == 11
    for key, totals in observed["changes"].items():
        held = sum(
            observed["scores"][p]["previous"]["miss"] - observed["scores"][p][key]["miss"]
            for p in balance_regression.history.PAST
        )
        assert held == totals["lost_risk"] - totals["restored_risk"]
    measured = load(balance_fit.OUT)
    for k, limit in measured["caps"].items():
        for kind in balance_fit.FOLDS:
            assert measured["alternatives"][k][kind]["additional"]["wrong"] <= limit


def test_control_positives_do_not_excuse_adding_an_uncited_deadline():
    values = ["AAAA", "RRRR"] * 60
    assert second.control(values)["context"]
    for j in range(4):
        values[-1 - 2 * j] = "AAAA"
    assert not second.control(values)["context"] and second.control(values)["passed"]
    for j in range(4):
        values[1 + 2 * j] = "AAAA"
    assert not second.control(values)["passed"]


def test_series_omission_removes_every_answer_and_preserves_negative_differences():
    from scripts.public_eval import balance_stability as study

    def one(cluster, recovered):
        return {
            "record": {"cluster": cluster},
            "statements": [
                dict(
                    label="A",
                    detail="",
                    before="stop" if recovered else "pass",
                    after="pass" if recovered else "stop",
                ),
                dict(
                    label="R", detail="主体", before="pass", after="stop" if recovered else "pass"
                ),
            ],
        }

    groups = [one(3, True), one(3, True), one(4, False), one(5, False)]
    check = study.series(groups, "after", "before")
    assert check["groups"] == 3 and check["largest_requests"] == 2
    assert check["overall"]["wrong"] == 0 and check["overall"]["miss"] == 2
    assert check["together"] == 2 and check["exceptions"] == [3]
    assert check["wins"] == 1 and check["losses"] == 2
    assert study.two_sided(0, 0) == 1
    assert study.two_sided(6, 0) == study.two_sided(0, 6) == 0.03125
