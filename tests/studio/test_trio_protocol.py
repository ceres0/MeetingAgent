"""Exercise the corrected CLI, pinned identities, and denominators without private text."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import (
    trio_checks as checks,
)
from scripts.public_eval import (
    trio_gate as gate,
)
from scripts.public_eval import (
    trio_ledger as ledger,
)
from scripts.public_eval import (
    trio_regression as regression,
)
from scripts.public_eval import (
    trio_report as report,
)
from scripts.public_eval import (
    trio_service as service,
)
from scripts.public_eval import (
    trio_slices as slices,
)
from scripts.public_eval import (
    trio_voice as voice,
)
from scripts.public_eval import (
    trio_wire as wire,
)
from scripts.public_eval.enterprise_archive import load, sha


def test_replay_target_is_bound_before_capturing_controls():
    # Exercise the actual runner path on any installed successor version.
    old = service.engine.target
    seen = []

    def check():
        assert service.engine.target is service.target
        seen.append(service.engine.HOME)

    with (
        patch.object(service.engine, "prepare_controls", check),
        patch.object(service, "__version__", "1.79.0"),
    ):
        service.run(True)
    assert seen == [service.HOME]
    assert service.engine.target is old


def test_every_pinned_response_keeps_the_same_reference_and_delivery_identity():
    assert ledger.verify("previous")["n"] == 40
    assert sha(ledger.sealed_source()) == load(wire.LOCK)["preseal_ledger"]
    for side in service.PANELS.values():
        run = load(service.target(side))
        ledger.receipt(side, run, "previous")
        fake = deepcopy(run)
        fake["code"]["studio"] = "0" * 64
        with pytest.raises(ValueError):
            ledger.receipt(side, fake, "previous")


def test_two_baselines_controls_and_answer_usefulness_are_separate_constraints():
    data, diag = report.calculate()
    assert data == load(report.OUT) and diag == load(report.READERS)
    assert data["selected"] == "previous"
    assert data["unique"] == 123 and data["statements"] == 128 and data["requests_total"] == 80
    assert (
        data["scores"]["current"] == data["scores"]["previous"] == load(report.DELIVERY)["scores"]
    )
    assert data["replication"]["with_controls"] == "previous"
    assert data["quality"] == dict(primary=True, secondary=True, repeats=True)
    test = data["decisions"]["confirming"]
    assert not test["previous"]["budget"] and test["previous"]["reader_budget"]
    assert not test["previous"]["useful"]
    assert all(test["history"].values()) and len(regression.PANELS) == 19
    for arm in gate.ARMS:
        assert not data["decisions"][arm]["old"]["budget"]


def test_cross_role_and_citation_counts_remain_paired():
    data = load(report.OUT)
    cost = data["costs"]
    assert cost["exhaustive"]["forced"] == cost["confirming"]["ranks"] == 90
    assert cost["confirming"]["sequences"] == 22
    assert cost["confirming"]["appeals"] == 12
    assert cost["screen_only"]["appeals"] == 0
    assert data["appeals"] == {}
    rows = load(checks.ORDER)["ranks"]
    assert len(rows) == data["statements"]
    cases = slices.partitions()
    assert cases["no_prior_guest"].isdisjoint(cases["outside_guest"])
    assert len(cases["no_prior_guest"] | cases["outside_guest"]) == 40


def test_reject_forced_path_being_overridden_by_an_earlier_wrapper():
    replies, *_ = ledger.load_results()
    cost = load(service.fees("candidate"))
    cost["counts"]["exhaustive"]["forced"] -= 1
    src = load(service.target("candidate"))["results"]["exhaustive"]
    with (
        patch.object(ledger, "load", return_value=cost),
        pytest.raises(ValueError, match="impossible"),
    ):
        ledger.counts("candidate", "exhaustive", src, replies)


def test_diagnostic_role_table_cannot_be_substituted_for_the_main_label():
    data = load(voice.OUT)
    assert voice.compare(data) == data["comparison"]
    before = load(wire.SECOND)["codes"]
    assert data["scores"] != before
    with pytest.raises(ValueError):
        voice.compare(data | {"scores": data["scores"][:-1]})
    with pytest.raises(ValueError):
        voice.compare(data | {"main": "0" * 64})
