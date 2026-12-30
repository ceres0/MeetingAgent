"""The public experiment should fail closed on altered views, budgets and controls."""

from copy import deepcopy

import pytest

from scripts.public_eval import (
    turns_encoder,
    turns_exhaustive,
    turns_features,
    turns_gate,
    turns_ledger,
    turns_length,
    turns_queue,
    turns_regression,
    turns_report,
    turns_service,
    turns_slices,
    turns_wire,
)
from scripts.public_eval.enterprise_archive import load


def test_frozen_receipts_match_the_current_product():
    data = turns_ledger.verify("previous")
    assert data["n"] == 58 and data["clusters"] == 53
    assert sum(row[1] for row in data["schedule"]) == 360
    assert set(turns_gate.METHODS) == set(
        sum((turns_service.MODES[v] for v in ("old", "previous", "candidate")), ())
    )
    strata = turns_slices.partitions()
    assert len(strata["three"]) == 22 and len(strata["precise"]) == 13
    assert len(strata["unmarked"]) == 32
    assert strata["two"].isdisjoint(strata["three"])
    assert strata["two"] | strata["three"] == set(range(58))


def test_reuse_is_lossless_and_duplicate_measurements_are_rejected():
    archive = load(turns_features.DATA)
    restored = turns_features.restore()
    assert len(restored) == 3285
    assert all(any(key.startswith("chain_") for key in r[-1]) for r in restored)
    archive["rows"][0][-1][2] = archive["rows"][0][-1][0]
    with pytest.raises(ValueError, match="sparse"):
        turns_features.decode(archive)


def test_holdout_survives_label_controls_but_fails_the_longitudinal_budget():
    observed = load(turns_report.OUT)
    assert all(observed["quality"].values())
    assert observed["selected"] == "previous"
    for name in turns_gate.ARMS:
        checks = observed["decisions"][name]
        assert checks["previous"]["budget"] and not checks["old"]["budget"]
        assert len(checks["history"]) == len(turns_regression.PANELS) == 17
        assert all(checks["history"].values())
    a = observed["scores"]["previous"]
    b = observed["scores"]["linked"]
    assert (a["miss"], b["miss"], a["false"], b["false"]) == (49, 34, 21, 20)
    assert observed["scores"]["exhaustive"] == b


def test_control_gates_are_applied_independently():
    s = deepcopy(load(turns_report.READERS)["readers"])
    assert all(turns_report.quality(s).values())
    s["controls"]["voice.edited"]["secondary_R"] = 8
    assert not turns_report.quality(s)["secondary"]
    assert turns_report.quality(s)["primary"]
    s["repeated"]["same"] = 22
    assert not turns_report.quality(s)["repeats"]


@pytest.mark.parametrize(
    "field,bad", [(0, "unknown"), (1, 0), (2, 421), (2, 1.5), (3, "not_read"), (5, 0)]
)
def test_two_stream_budgets_cannot_drift(field, bad):
    data = load(turns_length.OUT)
    rows = data["records"]
    assert data["groups"]["all"]["new"] == 13
    assert data["groups"]["all"]["lost"] == 0
    rows[0][field] = bad
    with pytest.raises(ValueError):
        turns_length.summarize(rows, data["pairs"])


@pytest.mark.parametrize("column", [1, 2])
def test_force_is_checked_on_each_eligible_item(column):
    receipt = load(turns_exhaustive.OUT)
    assert turns_exhaustive.summarize(receipt["observed"]) == receipt
    assert receipt["saved"] == 82
    forced = next(r for r in receipt["observed"]["exhaustive"]["rows"] if r[0])
    forced[column] = 0
    with pytest.raises(ValueError, match="ineffective"):
        turns_exhaustive.summarize(receipt["observed"])


def test_no_silent_truncation_of_the_third_reading():
    card = {"turns": [["A", "第一段"], ["B", "第二段"]], "refs": [2], "claim": "候选"}
    assert turns_encoder.content(card) == ("〔B〕第二段", "候选")
    receipt = load(turns_encoder.OUT)
    total = len(receipt["lengths"])
    assert total == len(load(turns_wire.GRADE)["entries"]) + 72
    seen = turns_encoder.assessment(receipt, total)
    assert len(seen) == 176
    k = next(i for i, n in enumerate(receipt["lengths"]) if n > 512)
    receipt["probabilities"][k] = [0, 1000000, 0]
    with pytest.raises(ValueError, match="full card"):
        turns_encoder.assessment(receipt, total)


def test_fixed_and_routed_have_identical_opportunity_counts():
    modes = load(turns_queue.OUT)["modes"]
    for group in modes.values():
        for rec in group.values():
            assert sum(rec["fixed"].values()) == sum(rec["routed"].values()) == rec["quota"]
    scope = modes["linked"]["all"]
    assert scope["fixed"]["R"] == 17
    assert scope["routed"] == {"A": 1, "R": 15, "U": 1}
