"""Check study thirteen without downloading a transcript, model or previous checkout."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import (
    executive_gate as gate,
)
from scripts.public_eval import (
    executive_ledger as ledger,
)
from scripts.public_eval import (
    executive_reconstruction as search,
)
from scripts.public_eval import (
    executive_regression as historical,
)
from scripts.public_eval import (
    executive_report as report,
)
from scripts.public_eval import (
    executive_service as service,
)
from scripts.public_eval.enterprise_archive import load


def test_current_is_not_the_first_research_choice():
    data, readings = report.calculate()
    assert data == load(report.OUT) and readings == load(report.READERS)
    assert data["quality"] == dict(primary=True, secondary=True, repeats=True)
    assert data["selected"] == "previous"
    for k in gate.ARMS:
        trial = data["decisions"][k]
        assert trial["previous"]["budget"] and trial["previous"]["reader_budget"]
        assert not trial["old"]["budget"] and not trial["old"]["reader_budget"]
        assert len(trial["history"]) == 21 and all(trial["history"].values())
    shipped = load(report.DELIVERY)
    assert data["scores"]["current"] == data["scores"]["previous"] == shipped["scores"]
    assert report.delivery(data) == shipped
    assert shipped["count"] == 86 and shipped["history_count"] == 3158
    assert data["statements"] == data["unique"] == 134


def test_control_families_and_blind_repeats_require_separate_passes():
    source = load(report.READERS)["readers"]
    assert all(report.quality(source).values())
    missing = deepcopy(source)
    missing["controls"]["aim.edited"]["secondary_R"] = 7
    assert report.quality(missing) == dict(primary=True, secondary=False, repeats=True)
    missing = deepcopy(source)
    missing["repeated"]["same"] = 20
    assert report.quality(missing) == dict(primary=True, secondary=True, repeats=False)
    assert search.calculate() == load(search.REPORT)


def test_restoring_independent_items_does_not_make_a_full_answer():
    data = load(report.OUT)
    a = gate.ARMS[0]
    assert data["complete"][a] == data["complete"]["previous"] == 13
    assert data["requests"][a]["restored"] == {"A": 1}
    assert data["requests"][a]["partial_recovery"] == 1
    assert data["contributions"]["flat"] == {}
    assert data["costs"][a]["sequences"] == 22
    assert data["costs"]["exhaustive"]["sequences"] == 70
    assert data["costs"]["exhaustive"]["forced"] == data["costs"][a]["ranks"] == 69
    assert all(
        not data["costs"][m][k]
        for m, k in (
            ("no_numeric", "isolation"),
            ("no_contrast", "graphs"),
            ("no_recovery", "blocks"),
        )
    )


@pytest.mark.parametrize("change", ["duplicate", "missing", "altered", "boolean"])
def test_history_integrity_uses_full_sequence_not_count_of_changes(change):
    rows, before = historical.earlier()
    data = load(historical.DATA)
    entries = data["changes"][gate.ARMS[0]]
    if change == "duplicate":
        entries.insert(0, deepcopy(entries[0]))
    elif change == "missing":
        entries.pop()
    elif change == "boolean":
        entries[0][1][1][0] = True
    else:
        data["digests"][gate.ARMS[0]] = "0" * 64
    with (
        patch.object(historical, "earlier", return_value=(rows, before)),
        patch.object(historical, "load", return_value=data),
        pytest.raises(ValueError),
    ):
        historical.expand()


def test_replay_rejects_a_mismatched_version_or_profile():
    source = load(service.target("delivery"))
    ledger.receipt("delivery", source, "previous")
    with pytest.raises(ValueError):
        ledger.receipt("delivery", source, "attributed")
