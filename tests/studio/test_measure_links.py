"""Constructed metric binding contrasts. The original lexical checks remain in force."""

import pytest

from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.measure_links import measure_issue


@pytest.mark.parametrize(
    ("original", "short", "issue"),
    [
        ("归属于母公司股东的净利润为8亿元。", "净利润8亿元。", "basis"),
        ("净利润为8亿元。", "归母净利润8亿元。", "basis"),
        ("扣非净利润为6亿元。", "净利润6亿元。", "basis"),
        ("经营活动产生的现金流量净额为3亿元。", "现金流量净额3亿元。", "basis"),
        ("归属于股东的净资产为5亿元。", "净资产5亿元。", "basis"),
        ("订单额同比增长9%。", "营业收入同比增长9%。", "metric"),
        ("产能900台，产量600台。", "产量900台。", "metric"),
        ("产量同比增长9%。", "产量环比增长9%。", "comparison"),
        ("产量同比增长9%。", "产量同比下降9%。", "comparison"),
        ("归母净利润4亿元，同比增长12%。", "净利润增长12%。", "basis"),
        ("归母净利润4亿元，同比增长12%。", "归母净利润增长12%。", None),
        ("归属于上市公司股东的净利润为3亿元。", "归母净利润3亿元。", None),
        ("归母净利润为7亿元，净利润为8亿元。", "净利润8亿元。", None),
        ("归母净利润为7亿元，净利润为7亿元。", "净利润7亿元。", None),
        ("营收8亿元，净利润3亿元。", "净利润3亿元，营业收入8亿元。", None),
        ("营业收入同比增长7%，净利润同比增长7%。", "营收同比增长7%。", None),
        ("营业收入同比增长7%，利润率增长7%。", "净利润同比增长7%。", None),
        ("净资产收益率为12%。", "净资产收益率12%。", None),
        ("归母净利润为3亿元。另一个项目的预计投资为2亿元。", "净利润为2亿元。", None),
        ("去年归母净利润5亿元。", "去年归母净利润5亿元。", None),
    ],
)
def test_same_values_never_prove_the_reporting_basis(original, short, issue):
    name, span = measure_issue(original, short)
    assert name == ("measure_" + issue if issue else None)
    if span:
        assert original[slice(*span)]


def test_withhold_only_the_unbound_figure():
    doc = [{"id": "t1", "text": "归母净利润增长12%。"}, {"id": "t2", "text": "订单增长8%。"}]
    response = {
        "items": [
            {"refs": ["t1"], "text": "净利润增长12%。"},
            {"refs": ["t2"], "text": "订单增长8%。"},
        ]
    }
    check_result("ask", response, doc, strict_evidence=True)
    assert response["total"] == 1 and response["items"][0]["refs"] == ["t2"]
    assert response["withheld"][0]["source_span"] == [0, 2]


def check(source, claim):
    raw = {"k": {"id": "k", "text": source}}
    check_values([{"text": claim, "refs": ["k"]}], raw)
    assert raw["k"]["text"] == source


def test_tightly_matched_formats():
    check("技术人员135余人。", "技术人员超135人。")
    check("营业收入9亿元，同比增长11%。", "营收9亿元（+11%）。")
    check("净利润5亿元，环比增加8%。", "净利润5亿元（+8%）。")


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("技术人员135余人。", "技术人员135人。"),
        ("技术人员135余人。", "业务团队超135人。"),
        ("营业收入9亿元，同比下降11%。", "营收9亿元（+11%）。"),
        ("营业收入9亿元，同比增长11%。", "净利润9亿元（+11%）。"),
        ("营业收入9亿元，同比增长11%。", "营收9亿元（+12%）。"),
        ("营业收入9亿元，同比增长11%。", "营收9万元（+11%）。"),
        ("营业收入9亿元，同比增长11%。", "营收9亿元（-11%）。"),
        ("归母净利润5亿元，环比增加8%。", "净利润5亿元（+8%）。"),
        ("净利润5亿元，环比增加8%。其他项目增长8%。", "净利润5亿元（+8%）。"),
        ("净利润5亿元，环比未增长8%。", "净利润5亿元（+8%）。"),
    ],
)
def test_notation_never_fixes_a_different_metric_or_direction(source, claim):
    with pytest.raises(AgentError):
        check(source, claim)
