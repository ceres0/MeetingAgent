"""Reconcile the company study and the paired control diagnostic without transcripts."""

from collections import Counter
from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import (
    summit_affiliation as affiliations,
)
from scripts.public_eval import (
    summit_checks as checks,
)
from scripts.public_eval import (
    summit_gate as gate,
)
from scripts.public_eval import (
    summit_ledger as ledger,
)
from scripts.public_eval import (
    summit_regression as history,
)
from scripts.public_eval import (
    summit_report as report,
)
from scripts.public_eval import (
    summit_service as service,
)
from scripts.public_eval import (
    summit_slices as slices,
)
from scripts.public_eval import (
    summit_wire as wire,
)
from scripts.public_eval.enterprise_archive import canonical, load, sha


def test_joint_results_preserve_both_budgets_and_the_failed_reader_control():
    data, stats = report.calculate()
    assert data == load(report.OUT) and stats == load(report.READERS)
    assert (
        sha(report.OUT.read_bytes())
        == "0d5a78478e69762cd250f6253a628ffcbee319af847cef052ce3a0f1fde5037a"
    )
    assert data["selected"] == "previous"
    assert data["quality"] == dict(primary=True, secondary=False, repeats=True)
    assert report.delivery(data) == load(report.DELIVERY)
    assert (
        load(report.DELIVERY)["scores"] == data["scores"]["previous"] == data["scores"]["current"]
    )
    assert data["statements"] == data["unique"] == 123 and data["requests_total"] == 72
    assert len(history.PANELS) == 23
    for mode in gate.ARMS:
        assert all(data["decisions"][mode]["history"].values())
        assert not data["decisions"][mode]["old"]["budget"]
        assert not data["decisions"][mode]["previous"]["budget"]


def test_independent_paired_control_counts_use_thresholded_vote_and_never_overwrite_the_study():
    assert sha(ledger.sealed_source()) == load(wire.LOCK)["preseal_ledger"]
    source = load(wire.GRADE)["controls"]
    codes = load(wire.SECOND)["codes"][-len(source) :]
    # The second character is the thresholded vote. Compare positives and
    # negatives separately, then intersect their ordinal within each family.
    sets = {}
    for i, ((kind, side, mark, *_), code) in enumerate(zip(source, codes, strict=True)):
        assert len(code) == 4
        positions = sets.setdefault(kind, {"primary": set(), "secondary": set()})
        if mark[1] == "A" if side == 0 else mark[1] in ("D", "I"):
            positions["primary"].add(i)
        if code[1] == "AR"[side]:
            positions["secondary"].add(i)
    counts = Counter()
    for k, tests in sets.items():
        for name, hits in (tests | {"both": set.intersection(*tests.values())}).items():
            counts[k + "_" + name] = sum(i + 1 in hits for i in hits if not i % 2)
    result = load(slices.OUT)
    assert counts == slices.matched() == result["matched"]
    assert (
        counts["voice_secondary"] == 6 and counts["aim_both"] == 5 and counts["citation_both"] == 10
    )
    assert (
        sha(canonical(result["groups"]))
        == "463e907b4fc46eec89f4edf1b4661a8fe1dce2c38c3fc10681b2280a2ec73121"
    )


def test_fixed_volume_and_timing_do_not_imply_improved_recall():
    x = load(report.OUT)
    full = gate.ARMS[0]
    a, b = x["costs"][full], x["costs"]["exhaustive"]
    assert (a["probes"], b["probes"]) == (17, 48)
    assert (a["sequences"], b["sequences"]) == (47, 81)
    assert x["scores"][full] == x["scores"]["exhaustive"]
    assert x["contributions"]["no_byline"] == {}
    rank = load(checks.PUBLIC / "summit-ranking.json")["modes"][full]["all"]
    assert rank["routed"]["R"] == rank["fixed"]["R"] == 15
    assert rank["common"] == 18 and rank["quota"] == 20
    assert len(rank["by_stratum"]) == 8


def test_reject_unmeasured_replica_or_changing_a_signature():
    records = ledger.load_results()[0]
    fees = load(service.fees("candidate"))
    altered = deepcopy(fees)
    altered["counts"]["exhaustive"]["probes"] -= 1
    raw = load(service.target("candidate"))["results"]["exhaustive"]
    with (
        patch.object(ledger, "load", return_value=altered),
        pytest.raises(ValueError, match="impossible"),
    ):
        ledger.counts("candidate", "exhaustive", raw, records)
    audit = load(affiliations.OUT)
    assert affiliations.verify(audit) == audit["summary"] and audit["summary"]["samples"] == 31
    audit["rows"][0][2] = audit["rows"][0][1]
    with pytest.raises(ValueError, match="invalid pair"):
        affiliations.verify(audit)
