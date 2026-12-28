"""Bounded counterexamples for decision grounds and earlier transfer failures."""

import pytest

from meeting_agent.studio.automatic_review import choose
from meeting_agent.studio.claim_guard import check_result


@pytest.mark.parametrize(
    ("source", "claim", "expected"),
    [
        (
            "二季度业务平稳，截至5月底，出货量增速达10%。",
            "二季度出货量同比增长10%。",
            "route_cutoff",
        ),
        ("设备维护周期有超过6个月的。", "维护周期最长6个月。", "route_direction"),
        ("调整对公司业务不会有明显影响。", "调整对公司业务无影响。", "route_intensity"),
        (
            "公司于2018年、2019年交付的测试中心运营情况良好。",
            "2018年至2019年测试中心运营良好。",
            "route_event_year",
        ),
        ("两项服务将占服务部门开支的25%。", "两项服务占服务部门开支的25%。", "qualifier_forecast"),
        ("三项产品占传感器所用材料的25%。", "三项产品占材料市场份额25%。", "route_ratio"),
        ("公司去年归母净利润为8亿元。", "公司去年净利润8亿元。", "measure_basis"),
        ("公司计划建设两个仓库。", "公司建设两个仓库。", "qualifier_plan"),
    ],
)
def test_matched_anchors_can_support_a_decision(source, claim, expected):
    d = choose(source, claim)
    assert d.action == "withhold" and d.issue == expected
    assert d.public()["route"]["detail"]
    assert choose(source, claim, strict=True).action == "withhold"


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("设备维护周期有超过6个月的。", "设备维护周期有超6个月的。"),
        ("截至5月底，设备交付量增长10%。", "截至5月底交付量增10%。"),
        ("截至5月底，设备交付量增长10%。二季度销售增长10%。", "二季度销售增长10%。"),
        ("新车间于2021年交付。", "2021年交付了新车间。"),
        ("公司预计下半年发电量增长。", "公司预计下半年发电量增长。"),
        ("预计公司明年新增业务。", "公司明年新增业务。"),
        ("公司争取业务覆盖更多地区。", "公司努力扩大业务覆盖范围。"),
        ("目前价格上下浮动范围均不超过20%。", "价格在基准价±20%内浮动。"),
        ("公司高度重视治理，未来将继续完善治理机制。", "公司将持续完善治理机制。"),
        ("产品的价格会随供需波动，销量不受重大影响。", "价格会随供需波动。"),
        ("服务能力提升后有望成为试点。", "未来有望成为试点。"),
        ("公司收入增长10%，利润增长10%。", "公司利润增长10%。"),
    ],
)
def test_paraphrase_or_inconclusive_evidence_is_not_enough(source, claim):
    assert choose(source, claim).action != "withhold"


def test_temporal_issue_keeps_a_safe_unicode_pointer():
    source = "📈二季度业务平稳，截至5月底，出货量增速达10%。"
    claim = "二季度出货量同比增长10%。"
    result = {"items": [{"text": claim, "refs": ["t1"]}]}
    check_result("ask", result, [{"id": "t1", "text": source}])
    assert not result["items"]
    note = result["withheld"][0]
    assert note["route"]["check"] == "binding"
    assert source[slice(*note["source_span"])] == "截至5月底"
    assert claim not in str(result)
