"""Contrast one edit at a time. No production rules receive study IDs or votes."""

import json
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_edits,
    claim_limits,
    claim_sequence,
)
from meeting_agent.studio import (
    claim_resolution as policy,
)
from tests.studio.test_predicate_review import record, run


@pytest.mark.parametrize("profile", policy.MODES)
@pytest.mark.parametrize(
    "original,altered,kind",
    [
        (
            "我们完成了软件验收，并负责运营。",
            "发言人A说发言人B完成了软件验收，并负责运营。",
            "exchange_speaker",
        ),
        ("我觉得我应该算是个维修技师。", "发言人A评价发言人C为维修技师。", "exchange_speaker"),
        (
            "线上预售火爆，设备在华南的销量增长。",
            "发言人A提到线上预售火爆推动了设备在华南的销量增长。",
            "exchange_join",
        ),
        (
            "我们准备了推广方案。渠道商已经完成产品交付。",
            "发言人A准备的推广方案促进了渠道商完成产品交付。",
            "exchange_join",
        ),
        ("如果天气转好才可以上门看车。", "发言人A表示可以上门看车。", "exchange_condition"),
        ("如果电源恢复，才可以进入控制室。", "发言人A表示可以进入控制室。", "exchange_condition"),
        ("首批上架超过100款产品。", "公司首批上架100款产品。", "route_direction"),
        (
            "报价已连续十九个交易日低于门槛，预计连续二十个交易日低于门槛。",
            "因连续二十个交易日低于门槛，公司可能收到通知。",
            "modality",
        ),
    ],
)
def test_supported_words_can_still_make_an_incorrect_statement(profile, original, altered, kind):
    c = run(record(original), altered, profile)
    assert not c["items"]
    assert c["withheld"][0]["issue"] in (kind, "condition", "actor")
    assert c["claim_protocol"] == "routing-16"


def test_repeated_fact_and_explicit_link_defeat_contrast():
    actions = record("如果天气转好才可以上门看车。", "目前可以上门看车。")
    assert not claim_edits.contrast(actions, ["t1", "t3"], "发言人A表示可以上门看车。")
    assert not claim_edits.contrast(actions, ["t1"], "发言人A表示在天气转好后可以上门看车。")
    pair = record("调整了配送班次，因此仓储成本降低。")
    assert not claim_edits.contrast(pair, ["t1"], "配送班次的调整带动了仓储成本降低。")
    assert not claim_edits.contrast(
        record("我们请发言人B介绍这件事，他已经完成了采购审核。"),
        ["t1"],
        "发言人A说发言人B完成了采购审核。",
    )


def test_uncertain_intent_is_different_from_asserting_an_observed_effect():
    rows = record("本月公司推广了产品，销售团队增加了预算。")
    candidate = "销售团队增加了预算，带动公司推广产品。"
    hint = policy.direct(rows, ["t1"], candidate, False)
    assert hint[1]["route"]["action"] == "remind"
    assert len(hint[1]["review_evidence"]) == 2
    assert policy.direct(rows, ["t1"], candidate, True)[1]["route"]["action"] == "withhold"


def test_guard_against_a_forecast_attached_to_another_period():
    rows = record("短期来看，设备价格上升的可能性较大。中长期更有信心。")
    assert claim_limits.moved_period(rows, ["t1"], "中长期设备价格上升的可能性较大。")
    assert not claim_limits.moved_period(rows, ["t1"], "短期设备价格上升的可能性较大。")


def test_proof_may_release_a_report_but_not_an_approval_even_under_extreme_scores():
    with patch.object(policy, "score", return_value=-100):
        rows = record(
            "展览将围绕智能制造和绿色能源，计划优先改善客户服务，做好客户接待，才能吸引新伙伴。"
        )
        text = "发言人A提出展览将围绕智能制造和绿色能源，并优先改善客户服务。"
        assert not run(rows, text, "off")["items"]
        assert run(rows, text, policy.MODES[0])["claim_advice"][0]["issue"] == "condition"
        assert not run(rows, text, policy.MODES[0], strict=True)["items"]
        assert not run(rows, text, policy.MODES[0], balanced=True)["items"]
        assert not run(
            record("合同尚未审批，如果审批通过销售方就可以交付。"),
            "发言人A表示销售方已经交付。",
            policy.MODES[0],
        )["items"]


def test_negation_variant_requires_local_subject_action_and_other_guards():
    original = "一部分用户没办法在家里面安装设备。"
    with patch.object(policy, "score", return_value=-100):
        approved = policy.equivalent_negative(
            record(original), ["t1"], "部分用户无法在家安装设备。"
        )
        assert approved and approved[1]["route"]["action"] == "remind"
        assert not policy.equivalent_negative(
            record(original), ["t1"], "部分员工无法在家安装设备。"
        )
        assert not policy.equivalent_negative(
            record(original), ["t1"], "部分用户无法在家退还样品。"
        )
        assert not policy.equivalent_negative(
            record(original), ["t1"], "部分用户并非无法在家安装设备。"
        )


def test_bounds_and_no_lexical_data_in_model_inputs():
    turns = record("柠檬商店提出启动全新的融资计划，其他部门应先核对合同。")
    f = claim_sequence.compare(turns, ["t1"], "柠檬商店提出启动融资计划。")
    assert f and all(0 <= v <= 1 for r in f for v in r.values())
    assert "柠檬" not in json.dumps(f, ensure_ascii=False)
    assert not claim_sequence.compare(turns, ["t1"], "供应商，" * 33)
    assert not claim_sequence.compare(turns, ["t1", "t1"], "供应商开始采购。")
