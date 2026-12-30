"""Invented counterexamples. These do not count toward the natural meeting score."""

import itertools
from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_coverage,
    claim_guard,
    clause_policy,
    dispute_review,
    dispute_sense,
    role_dispute,
)
from scripts.public_eval import (
    operators_fragility as fragility,
)
from scripts.public_eval import (
    operators_reconstruction as reconstruction,
)
from scripts.public_eval import (
    operators_service as service,
)


def office(*lines):
    return [
        dict(id=f"t{i}", speaker=who, text=line, part=0)
        for i, (line, who) in enumerate(
            zip(lines, ("主持人", "程南", "江月", "程南"), strict=True), 1
        )
    ]


def answer(lines, claim, refs, strict=False, balanced=False, verifier=None):
    old = deepcopy(lines)
    payload = dict(items=[dict(text=claim, refs=refs.copy())])
    with patch.multiple(clause_policy, GUARD=service.ARMS[0], RECOVER=True):
        claim_guard.check_result(
            "ask", payload, lines, verifier, strict_evidence=strict, balanced_evidence=balanced
        )
    assert old == lines
    for entry in payload.get("claim_advice", []) + payload.get("withheld", []):
        for span in entry.get("review_evidence", []):
            row = next(k for k in lines if k["id"] == span["ref"])
            assert span["cited"] == (span["ref"] in refs)
            assert 0 <= span["start"] < span["end"] <= len(row["text"])
        if entry in payload.get("withheld", []):
            assert not payload["items"] and claim not in str(entry)
    return payload


def test_scope_intersection_is_not_duty_transfer():
    lines = office(
        "上线后谁支持夜间值守？",
        "我们对于松林团队最期待的是改善值守流程，增加巡检次数。",
        "另一个话题是餐厅午餐。",
        "今天先把会议安排发出去。",
    )
    claim = "松林团队正在改善值守流程并增加巡检次数。"
    hit = role_dispute.dispute(lines, ["t2"], claim)
    assert hit and hit.kind == "recipient"
    assert answer(lines, claim, ["t2"])["withheld"]
    assert not role_dispute.dispute(lines, ["t2"], "我们希望松林团队改善值守流程。")
    lines[-1]["text"] = "松林团队已经确认改善值守流程，增加巡检次数。"
    assert not role_dispute.dispute(lines, ["t2", "t4"], claim)


def test_joint_responsibility_does_not_follow_an_entire_list():
    lines = office(
        "园区交接怎么安排？",
        "设备验收由雨燕机电主导。",
        "安防验收由雨燕机电和下游站点共同负责。",
        "后续开始例行检查。",
    )
    claim = "雨燕机电主导设备验收、安防验收。"
    result = role_dispute.dispute(lines, ["t2", "t3"], claim)
    assert result is not None and result.kind == "shared"
    assert {p["ref"] for p in result.evidence} == {"t2", "t3"}
    assert answer(lines, claim, ["t2", "t3"])["withheld"]
    assert not role_dispute.dispute(lines, ["t2"], "雨燕机电主导设备验收。")
    lines[2]["text"] = "安防验收由雨燕机电主导。"
    assert not role_dispute.dispute(lines, ["t2", "t3"], claim)


def test_consequence_from_a_question_is_not_a_pledge():
    lines = office(
        "更换分拣机的目的是减少冷库电费支出吗？",
        "仓库准备更换分拣机，下周先核实运输安排。",
        "其他议程另行公告。",
        "例会仍在周二。",
    )
    claim = "仓库准备更换分拣机，旨在减少冷库电费支出。"
    finding = role_dispute.dispute(lines, ["t2"], claim)
    assert finding and finding.kind == "purpose"
    assert [(u["ref"], u["cited"]) for u in finding.evidence] == [("t2", True), ("t1", False)]
    assert answer(lines, claim, ["t2"])["withheld"]
    lines[1]["text"] = "仓库准备更换分拣机，目的是减少冷库电费支出。"
    assert not role_dispute.dispute(lines, ["t2"], claim)


def test_directional_support_requires_both_ends_in_one_answer():
    lines = office(
        "渠道库存调整有何进展？",
        "通过引入周转托盘，从而提升调度效率。",
        "接下来介绍其他议题。",
        "工作人员会公布说明。",
    )
    claim = "库房通过引入周转托盘提升调度效率。"
    assert dispute_sense.method_support(lines, ["t2"], claim)["ref"] == "t2"
    lines[1]["text"] = "我们计划通过引入周转托盘完善储存。"
    lines[2]["text"] = "重新设计轮班是为了提升调度效率。"
    assert not dispute_sense.method_support(lines, ["t2", "t3"], claim)
    lines[2]["text"] = "通过提升调度效率，从而推动引入周转托盘。"
    assert not dispute_sense.method_support(lines, ["t2", "t3"], claim)


def test_reporting_is_not_automatic_authorization():
    lines = office(
        "今天介绍哪项课题？", "社区超市正在优化蔬菜配送。", "下周重新统计订单。", "等通知再安排。"
    )
    note = role_dispute.dispute(lines, ["t2"], "程南负责介绍超市的蔬菜配送。")
    assert note and note.kind == "discourse"
    tagged = dispute_review.resolve(
        lines,
        ["t2"],
        "程南负责介绍超市的蔬菜配送。",
        None,
        service.ARMS[0],
        strict=False,
        permit_release=True,
    )
    assert tagged[1]["route"]["action"] == "remind"
    lines[1]["text"] = "我负责介绍超市的蔬菜配送。"
    assert not role_dispute.dispute(lines, ["t2"], "程南负责介绍超市的蔬菜配送。")


@pytest.mark.parametrize(
    "bad",
    [
        "已通过审批",
        "通过预算审核",
        "通过项目验收",
        "通过测试后上线",
        "已经通过终审",
        "通过了质量认证",
        "尚未通过验收",
        "通过招标程序实施项目",
    ],
)
def test_approval_is_not_a_method(bad):
    assert not dispute_sense.reformulate(
        "modality", "仓库" + bad + "，将追加订单。", ["仓库希望签署协议。"]
    )


def test_no_reconsideration_overrides_strict_or_an_external_check():
    lines = office(
        "生产有什么风险？", "我们不希望仓储运输价格忽高忽低。", "下周请再次确认。", "今天不作决定。"
    )
    claim = "团队希望避免仓储运输价格忽高忽低。"
    held = "exchange_credit", dict(route={"action": "withhold"})
    with patch.object(dispute_review, "permit", side_effect=AssertionError("new recovery")):
        for strict, allowed in [(True, True), (False, False)]:
            assert (
                dispute_review.resolve(
                    lines,
                    ["t2"],
                    claim,
                    held,
                    service.ARMS[0],
                    strict=strict,
                    permit_release=allowed,
                )
                == held
            )
        for mode in [{"strict": True}, {"balanced": True}]:
            answer(lines, claim, ["t2"], **mode)
    lines[2]["part"] = 1
    assert not claim_coverage.profile(lines, ["t2", "t3"], claim)
    assert not claim_coverage.profile(lines, ["no-such-turn"], claim)


def test_exhaustive_scoring_changes_no_output():
    for level in dispute_review.LEVELS.values():
        for coverage, loss, score in itertools.product(
            (0, 0.2, 0.65, 0.99), (0, 0.1, 1), (-9, -1.5, 0, 1.5, 9)
        ):
            v = {"match_avg_direct": coverage, "match_avg_unmatched": loss, "match_avg_answer": 0.3}
            item = dispute_review.Review("exchange_condition", v, ())
            if not dispute_review.needed(item, level):
                assert not dispute_review.decision(item, level, score)


def test_bitset_matches_reference_subsequences():
    for a, b in [
        (
            "乙甲丙",
            "甲乙丙",
        ),
        ("a34", "3a45"),
        ("负责人", ""),
        ("复核", "核复"),
        ("原文", "事原文"),
    ]:
        common = 0
        for length in range(1, len(a) + 1):
            for seq in itertools.combinations(a, length):
                it = iter(b)
                if all(c in it for c in seq):
                    common = length
        assert claim_coverage.runs(a, claim_coverage.bitmap(b)) == common


def test_reference_mask_keeps_real_product_ids():
    turns = [["发言人A", "T2 是第二款设备。"]]
    assert (
        reconstruction.hide_indices("T2 设备降价了[引用 T2]，另见 t3。", turns)
        == "T2 设备降价了[引用 〔序号隐去〕]，另见 〔序号隐去〕。"
    )


def test_fragility_groups_duplicates_and_includes_equality():
    rows = [dict(slot=1, label="R", before="pass", after="stop")] * 2 + [
        dict(slot=2, label="A", before="pass", after="pass")
    ]
    s = fragility.stress(rows, {1: {"A"}, 2: {"A"}}, "after", "before")
    assert s["distinct"] == 2 and s["disputed"] == 1
    assert s["fp"]["current"] == -2 and s["fp"]["worst"] == 194
    assert s["fp"]["minimum"] == s["miss"]["minimum"] == 1
    assert fragility.first_change([(-1, [0])])["minimum"] is None
    assert fragility.first_change([(1, [0])])["minimum"] == 1
