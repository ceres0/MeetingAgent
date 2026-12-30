"""Small independent cases. Never use the hidden questions as test strings."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
    context_route,
    organization_check,
)
from meeting_agent.studio import (
    qualification_review as relief,
)


def meeting():
    return [
        dict(id=f"t{i}", speaker=name, text=text)
        for i, (name, text) in enumerate(
            (
                ("提问A", "下一季度的供应计划是什么？"),
                ("发言人B（远帆电子）", "公司计划开发便携式水质监测设备，并在西部增设维修网点。"),
                ("提问C", "贵司的门店会如何安排？"),
                ("发言人D（星海物流）", "公司将优化周末配送路线，提升商户的订单周转效率。"),
            ),
            1,
        )
    ]


def run(rows, refs, claim, strict=False):
    doc = dict(items=[dict(text=claim, refs=refs)])
    with patch.object(clause_policy, "GUARD", "targeted"):
        claim_guard.check_result("ask", doc, rows, strict_evidence=strict)
    assert doc["claim_checks"]["attempts"] == 0
    return doc


@pytest.mark.parametrize("subject", ["远帆电子", "公司"])
def test_the_issuer_can_report_an_action_without_carrying_it_out(subject):
    rows = meeting()
    rows[1]["text"] = "该子" + rows[1]["text"]
    before = deepcopy(rows)
    wrong = subject + "计划开发便携式水质监测设备。"
    assert organization_check.inspect(rows, ["t2"], wrong)[0] == "role"
    result = run(rows, ["t2"], wrong)
    assert not result["items"] and result["withheld"][0]["issue"] == "exchange_speaker"
    assert wrong not in str(result)
    assert before == rows
    assert (
        organization_check.inspect(rows, ["t2"], subject + "的子公司计划开发便携式水质监测设备。")
        is None
    )
    rows[1]["text"] += "公司计划开发便携式水质监测设备，并会与其合作。"
    assert organization_check.inspect(rows, ["t2"], wrong) is None


def test_connected_goals_and_assigned_work_are_not_the_same():
    rows = meeting()
    result = organization_check.inspect(
        rows, ["t2", "t4"], "公司在西部增设维修网点，旨在提升商户的订单周转效率。"
    )
    assert result[0] == "link"
    assert {t["ref"] for t in result[1]} == {"t2", "t4"}
    for mark in result[1]:
        s = rows[int(mark["ref"][1:]) - 1]["text"]
        assert mark["cited"] and 0 <= mark["start"] < mark["end"] <= len(s)
    assert not organization_check.inspect(
        rows, ["t2", "t4"], "两家企业分别在西部增设维修网点、优化周末配送路线。"
    )
    assert not organization_check.inspect(
        rows, ["t2", "t4"], "远帆电子介绍西部增设维修网点，星海物流优化周末配送路线。"
    )


@pytest.mark.parametrize(
    "a,b", [("同一企业", "同一企业"), ("财务部", "采购部"), ("董事长", "总经理"), ("甲部", "")]
)
def test_compatible_speakers_and_departments_cannot_supply_duplicate_companies(a, b):
    rows = meeting()
    rows[1].update(speaker=f"张山（{a}）")
    rows[3].update(speaker=f"王青（{b}）")
    claim = "公司在西部增设维修网点，优化周末配送路线。"
    assert not organization_check.inspect(rows, ["t2", "t4"], claim)


def test_citations_are_never_added_and_events_stay_separate():
    rows = meeting()
    refs = ["t2", "t4"]
    claim = "公司在西部增设维修网点，优化周末配送路线。"
    assert organization_check.inspect(rows, refs, claim)
    assert not organization_check.inspect(rows, ["t4"], claim)
    rows[-1]["part"] = "other"
    assert not organization_check.inspect(rows, refs, claim)


def test_topic_does_not_prove_an_event_or_subsequent_silence():
    rows = meeting()
    rows[-1].update(speaker="提问D", text="新供应商的产品检验标准有什么变化？")
    text = "新供应商的产品检验标准未在发言中明确说明。"
    ref = relief.last_question(rows, ["t4"], text)
    assert ref and ref.ref == "t4"
    assert not relief.last_question(rows, ["t4"], "确定新供应商的产品检验标准未在发言中明确说明。")
    assert not relief.last_question(rows, ["t4"], "新供应商的产品检验标准没有公布。")
    assert not relief.last_question(rows, ["t4"], "零配件合同未在发言中明确说明。")
    rows.append(dict(id="t5", speaker="发言人E", text="问题可以明确。"))
    assert not relief.last_question(rows, ["t4"], text)


def test_keep_the_complete_denial_only():
    rows = meeting()
    src = "对于您关心的城东停车场项目，目前没有需要说明的其他变化。谢谢。"
    text = "项目目前没有需要说明的其他变化。"
    rows[1]["text"] = src
    assert relief.original_negative(rows, ["t2"], text)
    assert not relief.original_negative(rows, ["t2"], text.replace("其他", ""))
    assert not relief.original_negative(rows, ["t2"], text.replace("没有", "有"))
    for bad in ("如果预算有结余，" + src, src + "更正，实际有变化。", src.replace("关心", "否认")):
        rows[1]["text"] = bad
        assert not relief.original_negative(rows, ["t2"], text)


def test_same_sentence_and_competing_match_are_both_required_for_a_discount():
    values = dict(p_edge_weak=0.8, p_edge_local=0.2, trace_goal=1)
    assert context_route.condition("edge", "通过扩大库容降低缺货率", values) == 1
    assert (
        context_route.condition("edge", "通过扩大库容降低缺货率", dict(values, p_edge_local=0.9))
        > 1
    )
    assert context_route.condition("edge", "研究报告。通过扩大库容降低缺货率", values) > 1
    assert context_route.condition("edge", "扩大库容，推动研发", values) > 1
