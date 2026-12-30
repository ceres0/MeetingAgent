"""The later checks must not be allowed to alter the input cohorts or ballots."""

from copy import deepcopy

import pytest

from scripts.public_eval import (
    round_agreement as recoding,
)
from scripts.public_eval import (
    round_features as inputs,
)
from scripts.public_eval import (
    round_fit as train,
)
from scripts.public_eval import (
    round_gate as gate,
)
from scripts.public_eval import (
    round_ledger as ledger,
)
from scripts.public_eval import (
    round_overlap as overlap,
)
from scripts.public_eval import (
    round_queue as priority,
)
from scripts.public_eval import (
    round_report as report,
)
from scripts.public_eval import (
    round_rotation as aliases,
)
from scripts.public_eval import (
    round_slices as strata,
)
from scripts.public_eval import (
    round_wire as wire,
)
from scripts.public_eval.enterprise_archive import load


def test_dense_and_sparse_tables_round_trip():
    table = load(inputs.DATA)
    decoded = inputs.decode(table)
    assert len(inputs.validate(decoded)) == 3048
    assert inputs.encode(decoded) == inputs.DATA.read_bytes()
    first = table["rows"][0][-1]
    previous = first[2]
    first[2] = first[0]
    with pytest.raises(ValueError, match="sparse"):
        inputs.decode(table)
    first[2] = previous
    first[1] += 0.00001
    with pytest.raises(ValueError, match="lossy"):
        inputs.decode(table)


def test_per_batch_constraint_is_checked_in_addition_to_both_folds():
    safe = ((0, 0, 0), (0, 10.0))
    expensive = ((10, 10, 10), (70, 1.0))
    distributed = ((12, 13, 4), (60, 2.0))
    restricted = ((4, 4, 2), (30, 3.0))
    options = {k: [safe] for k in train.policy.FAMILIES}
    name = train.policy.FAMILIES[0]
    options[name] = [safe, expensive, distributed, restricted]
    cuts = train.budgets(options)
    assert [v[name] for v in cuts.values()] == [2.0, 2.0, 3.0]


def test_public_receipts_and_upper_limits_can_be_checked_without_raw_articles():
    sample = ledger.verify()
    assert len(sample["metadata"]) == 160 and sum(z[1] for z in sample["schedule"]) == 1054
    groups = strata.partitions()
    assert len(groups["three"]) == 127 and len(groups["precise"]) == 116
    assert len(groups["long"]) == 133 and len(groups["recent_multi"]) == 64
    assert groups["top"].isdisjoint(groups["omit_top"])
    assert not groups["long"] & groups["short"]
    assert load(wire.LOCK)["order"] == list(gate.ARMS)


def test_no_shared_participant_or_publication_month_within_any_draw():
    g = overlap.graph()
    result = overlap.enumerate_sets()
    assert len(result) == len(set(result)) == 256
    assert set().union(*result) == set(range(160))
    assert min(map(len, result)) == 68 and max(map(len, result)) == 78
    for subset in result:
        for i, nearby in enumerate(g):
            assert (i in subset) == (not nearby.intersection(subset))


def test_well_formed_rotation_cannot_change_the_content_or_cited_ids():
    row = dict(
        turns=[["发言人A", "我来跟进。"], ["发言人B", "谢谢发言人A。"]],
        refs=[1],
        claim="发言人A提出跟进。",
    )
    initial = deepcopy(row)
    rendered = aliases.rotate(row)
    assert rendered["claim"] == "发言人N提出跟进。"
    assert rendered["turns"] == [["发言人N", "我来跟进。"], ["发言人O", "谢谢发言人N。"]]
    assert row == initial and rendered["refs"] == [1]
    assert aliases.rotate(row | {"claim": "A提出跟进。"}) is None
    assert aliases.rotate(row | {"claim": "发言人C提出跟进。"}) is None


def test_repeated_or_unpriced_reader_actions_are_invalid():
    receipt = dict(
        order=[0, 2],
        scores=["ARAR", "AAAA"],
        cut=1.75,
        cost=dict(calls=4, after_cache=120, tokens=440, ms=1200),
    )
    baseline = dict(codes=["AAAA", "RRRR", "ARAR"], cut=1.75)
    assert recoding.mapping(receipt, baseline) == {0: "ARAR", 2: "AAAA"}
    for change in [
        dict(order=[2, 0]),
        dict(order=[0, 0]),
        dict(order=[0, 3]),
        dict(cut=2.0),
        dict(scores=["AAAA", "AAAA", "AAAA"]),
        dict(cost=receipt["cost"] | {"calls": 2}),
    ]:
        with pytest.raises(ValueError):
            recoding.mapping(receipt | change, baseline)


def test_control_failures_preclude_promotion():
    cases = {}
    for kind in ("voice", "aim", "citation"):
        cases[kind + ".edited"] = {"n": 16, "primary_R": 12, "secondary_R": 12}
        cases[kind + ".plain"] = {"n": 16, "primary_A": 12, "secondary_A": 12}
    data = dict(controls=cases, repeated={"total": 56, "same": 48})
    assert all(report.quality(data).values())
    cases["voice.edited"]["primary_R"] = 11
    cases["aim.plain"]["secondary_A"] = 11
    data["repeated"]["same"] = 47
    assert not any(report.quality(data).values())


def test_ranked_withdrawals_cannot_be_marked_mandatory_retroactively():
    row = dict.fromkeys(gate.METHODS, "pass")
    priority.check(row, None)
    with pytest.raises(ValueError):
        priority.check(row, "mandatory")
    row["responsive"] = "stop"
    with pytest.raises(ValueError):
        priority.check(row, None)
    with pytest.raises(ValueError):
        priority.check(row, ["missing", 123])
