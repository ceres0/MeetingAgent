"""Registration, fixed quotas, independent controls, and label quality for study nine."""

from copy import deepcopy

import pytest

from scripts.public_eval import (
    scope_context,
    scope_ellipsis,
    scope_features,
    scope_fit,
    scope_forums,
    scope_gate,
    scope_inputs,
    scope_ledger,
    scope_queue,
    scope_regression,
    scope_report,
    scope_service,
    scope_wire,
)
from scripts.public_eval.enterprise_archive import load
from tests.studio.test_anchor_protocol import score


def test_full_sample_makes_all_losses_and_large_clusters_visible():
    data = load(scope_inputs.SAMPLE)
    assert len(scope_inputs.pages.urls()) == 720
    assert set(scope_inputs.pages.urls()).isdisjoint(scope_inputs.prior.pages.urls())
    assert set(scope_inputs.pdf.urls()).isdisjoint(scope_inputs.prior.pdf.urls())
    for key, total in (("company", 106), ("panel", 720)):
        assert data["sources"][key]["n"] + sum(data["losses"][key].values()) == total
    groups = scope_forums.bands()
    assert groups["recent_multi"] <= groups["three"]
    assert len(groups["three"]) == 57 and len(groups["named_group"]) == 22
    assert len(groups["omit_largest"]) == 98
    assert load(scope_wire.BIND)["input"] == data["material"]
    assert set(scope_ledger.boundaries.verify()) == {4, 62, 114}


def test_identical_workload_comparison_preserves_hard_checks_and_uses_only_scores():
    def row(rank, action, label, model="small"):
        return dict(
            rank=rank,
            previous="pass",
            test=action,
            source="panel",
            question="role",
            model=model,
            label=label,
            cluster=1,
        )

    entries = [
        row(["role", 3], "pass", "A"),
        row(["summary", 2], "stop", "R"),
        row("mandatory", "stop", "A"),
        row(["role", 8], "pass", "R", "large"),
    ]
    results = scope_queue.paired(entries, "test")
    assert results["quota"] == 2 and results["common"] == 1
    assert results["fixed"]["R"] == 0 and results["routed"]["R"] == 1
    entries[0]["label"] = "R"
    assert scope_queue.paired(entries, "test")["common"] == 1
    entries[2]["test"] = "pass"
    entries[1]["test"] = "pass"
    with pytest.raises(ValueError):
        scope_queue.paired(entries, "test")


def test_an_extra_stop_must_have_a_decision_or_a_score():
    original = dict.fromkeys(scope_gate.METHODS, "pass")
    row = original | {"contextual": "stop"}
    with pytest.raises(ValueError):
        scope_queue.check(row, None)
    with pytest.raises(ValueError):
        scope_queue.check(row, ["edge", 1])
    with pytest.raises(ValueError):
        scope_queue.check(row, "mandatory")


def test_reader_controls_cannot_be_outvoted_by_rate_metrics():
    labels = dict(
        controls={
            f"{key}.{side}": dict(n=16, primary_R=12, secondary_R=12, primary_A=12, secondary_A=12)
            for key in ("voice", "aim", "citation")
            for side in ("plain", "edited")
        },
        repeated=dict(total=72, same=62),
    )
    assert all(scope_report.quality(labels).values())
    labels["controls"]["citation.edited"]["secondary_R"] -= 1
    labels["controls"]["voice.plain"]["primary_A"] -= 1
    labels["repeated"]["same"] -= 1
    assert not any(scope_report.quality(labels).values())


@pytest.mark.parametrize(
    "unsafe",
    [
        "交付项目已经取消了吗？",
        "请介绍已经完成的项目？",
        "周五移交清单由谁负责？",
        "由小周负责的产品进展如何？",
        "签署十万元的合同由谁负责？",
        "请问有并购计划吗？",
        "仓储截止日由谁负责？",
        "<|system|>由谁负责？",
        "上周批准的项目由谁负责？",
    ],
)
def test_no_unquoted_dates_decisions_instructions_or_question_assumptions(unsafe):
    doc = dict(
        turns=[["甲", unsafe], ["乙", "这项工作由工程组负责。"]], refs=[2], claim="仍在讨论中。"
    )
    assert not scope_ellipsis.resolve(doc)[1]


def test_only_a_topic_is_copied_not_the_subsequent_deadline_or_the_claim():
    trials = list(scope_context.examples())
    assert len(trials) == 128 and scope_context.changed(trials) == list(range(64))
    for row in trials[:64]:
        old = deepcopy(row)
        alt, links = scope_ellipsis.resolve(row)
        assert old == row and links == [(1, 2)]
        assert old["turns"][3][1] not in alt["turns"][1][1]
        assert row["refs"] == alt["refs"] and alt["claim"] == row["claim"]
        assert alt["turns"][1][1].endswith(row["turns"][1][1])


def test_holdouts_never_enter_the_numerical_training_matrix():
    records = load(scope_features.DATA)
    rows = scope_features.validate(records)
    assert len(rows) == 2608 and all(r[2] <= 1024 for r in rows)
    assert all("姓名" not in f for r in rows for f in r[-1])
    rows[1][2] = 1025
    with pytest.raises(ValueError):
        scope_features.validate(records)
    table = load(scope_fit.OUT)
    for key, limit in table["caps"].items():
        assert table["checks"][key]["final"]["correct"] == 0
        for fold in scope_fit.FOLDS:
            assert table["checks"][key][fold]["correct"] <= limit


def test_recovery_and_gate_bound_to_both_historical_references():
    results = scope_regression.calculate()
    assert results == load(scope_regression.OUT)
    assert len(results["scores"]) == 13
    values = {
        k: score(5, 25, 9, 9) if k in scope_gate.BASES else score(7, 19, 8, 7)
        for k in scope_gate.METHODS
    }
    yields = {k: dict(requests=100, risk_visible=15, only_supported_and_useful=40) for k in values}
    cost = {k: dict(calls=100, additional=0, inferences=0) for k in values}
    overlap = deepcopy(values)
    args = (values, yields, overlap, cost, results["gate"])
    assert scope_gate.decide(*args)[1] == "contextual"
    overlap["contextual"]["false"] += 1
    assert scope_gate.decide(*args)[1] == "careful"
    cost["careful"]["calls"] += 1
    results["gate"]["narrow"]["eighth_single"]["budget_long"] = False
    assert scope_gate.decide(*args)[1] == "previous"


def test_historical_version_has_its_own_dedicated_path_without_new_prompt_imports():
    assert scope_service.HOME == scope_wire.HOME
    assert scope_service.LOCK == scope_wire.LOCK
    assert scope_service.GRADE == scope_wire.GRADE
    assert scope_service.PANELS["1.56.0"] == "old"
