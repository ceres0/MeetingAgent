"""Recompute independent-reader sensitivity without loading meeting data."""

import pytest

from scripts.public_eval import enterprise_effects as study


def data():
    reading = study.read("bridge-reading")
    rows = study.expand(
        study.outcome("bridge", "1.46.0")["table"], reading, study.sources()["bridge"]
    )
    bits = "".join("1" if v["before"] == "pass" else "0" for v in rows)
    record = {
        "basis_only": [45, 49, 61, 62, 69, 70, 84],
        "second": reading["labels"],
        "ablations": dict.fromkeys(study.VARIANTS, bits),
    }
    return rows, record


def test_removing_accounting_scope_changes_both_denominators():
    rows, record = data()
    stats = study.sensitivity(rows, record)
    assert stats["kappa"] == 1.0 and stats["equal"] == 88
    assert stats["primary"] == stats["consensus"]
    assert stats["primary"]["before"]["R"] == 18
    assert stats["without_basis"]["before"]["R"] == 11
    assert stats["without_basis"]["before"]["miss"] == 6
    assert stats["without_basis"]["after"]["miss"] == 3
    assert stats["without_basis"]["after"]["false"] == 4


def test_disagreement_does_not_rewrite_primary():
    rows, record = data()
    record["second"][0] = "RR"
    stats = study.sensitivity(rows, record)
    assert stats["kappa"] < 1.0 and stats["equal"] == 86
    assert stats["primary"]["before"]["A"] == 60
    assert stats["consensus"]["before"]["A"] == 58
    assert stats["consensus"]["before"]["R"] == 18
    assert stats["second"]["before"]["R"] == 20


@pytest.mark.parametrize("what", ["assignment", "duplicate", "baseline", "model", "length"])
def test_disallow_selective_relabeling_or_missing_edges(what):
    rows, record = data()
    if what == "assignment":
        record["basis_only"].append(1)
    if what == "duplicate":
        record["basis_only"].append(45)
    if what == "baseline":
        record["ablations"]["old"] = "1" * 88
    if what == "model":
        record["ablations"].pop("no_metrics")
    if what == "length":
        record["second"].pop()
    with pytest.raises(ValueError):
        study.sensitivity(rows, record)
