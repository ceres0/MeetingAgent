"""Catch a changed decision, transcribed counts, swapped column or misleading label."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import (
    field_scorecard as cards,
)
from scripts.public_eval import (
    industry_ledger as ledger,
)
from scripts.public_eval import (
    industry_regression as history,
)
from scripts.public_eval import (
    industry_report as report,
)
from scripts.public_eval import (
    industry_slices as slices,
)
from scripts.public_eval import (
    industry_wire as wire,
)
from scripts.public_eval.enterprise_archive import load, sha


def test_live_control_is_unchanged_even_if_it_exceeds_the_old_budget():
    data, readers = report.calculate()
    assert data == load(report.OUT) and readers == load(report.READERS)
    assert (
        sha(report.OUT.read_bytes())
        == "355e445bc06d11dd87f1c1571e5a1a8450851fdd96b201b578f6d89c557a7d80"
    )
    assert data["selected"] == "previous"
    assert all(data["quality"].values())
    for trial in history.ARMS:
        assert all(data["decisions"][trial]["history"].values())
        assert len(data["decisions"][trial]["history"]) == 25
        assert not data["decisions"][trial]["old"]["budget"]
    assert not data["decisions"]["targeted"]["old"]["reader_budget"]
    assert data["scores"]["previous"] == data["scores"]["current"]
    assert report.delivery(data) == load(report.DELIVERY)
    assert (data["windows"], data["requests_total"], data["statements"], data["unique"]) == (
        60,
        120,
        274,
        269,
    )
    for group in ("scores", "shared"):
        reference = data[group]["old"]
        ceiling = reference["false"] + reference["A"] * 2 // 100
        assert data[group]["targeted"]["false"] > ceiling
        assert data[group]["targeted"]["false"] < data[group]["previous"]["false"]
        assert data[group]["targeted"]["miss"] < data[group]["previous"]["miss"]


def test_disagreement_panel_uses_actual_baseline():
    all_cards = cards.dataset()
    for key, ref in [
        ("turns", "1.56"),
        ("trio", "1.78"),
        ("executive", "1.80"),
        ("summit", "1.82"),
        ("industry", "1.84"),
    ]:
        card = next(m for m in all_cards if m.get("readers") and m["source"] == key + "-readers")
        assert card["first"] == ref + " 默认"
        original = cards.load(key + "-evaluation")["scores"][
            "old" if key == "turns" else "previous"
        ]
        assert card["rows"][0]["before"][2] == f"{original['miss']:,} / {original['R']:,}"
    with pytest.raises(ValueError):
        cards.reference_label("industry-readers", {"scores": {"base": {"false": -1}}})


def test_each_paired_control_uses_the_predeclared_vote_column():
    n = len(load(wire.GRADE)["entries"])
    codes = load(wire.SECOND)["codes"][n:]
    assert len(codes) == 60
    values = slices.matched()
    assert values["voice_secondary"] == values["aim_secondary"] == 10
    assert values["citation_primary"] == 9 and values["citation_secondary"] == 8
    assert sum(values[k + "_secondary"] for k in ("voice", "aim", "citation")) == sum(
        codes[i][1] == "A" and codes[i + 1][1] == "R" for i in range(0, 60, 2)
    )
    assert len(slices.partitions()["new_speakers"]) == 57


def test_missing_or_renumbered_receipt_is_rejected():
    with patch.object(ledger, "FROZEN", "1" * 64), pytest.raises(ValueError):
        ledger.verify()
    data = deepcopy(load(report.OUT))
    data["selected"] = "targeted"
    with pytest.raises(ValueError):
        report.delivery(data)
