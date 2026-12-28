"""Protect the two previous real regressions with anonymized minimal examples."""

import pytest

from meeting_agent.studio import selective_review as prior
from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.market_review import advise, choose, original


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        (
            "对比若干国家后，选择最适合自身需求的地点建设交付基地。",
            "公司选择最适合自身需求的地点建设交付基地。",
        ),
        (
            "装备行业仍受到宏观经济环境、行业周期等相关因素的影响，景气度未有明显好转。",
            "装备行业仍受宏观经济环境、行业周期等因素影响，景气度未明显好转。",
        ),
    ],
)
def test_disambiguate_an_existing_link(source, claim):
    assert prior.choose(source, claim).action == "withhold"
    assert choose(source, claim).action != "withhold"


@pytest.mark.parametrize(
    ("s", "c"),
    [
        ("公司鼓励员工持股，员工通过平台间接持有股份。", "公司通过平台间接持有股份。"),
        ("成本增加导致项目延期。", "项目延期导致成本增加。"),
        ("小组向车间提供服务。", "车间向小组提供服务。"),
        ("新签合同中，直销业务占比为25%。", "直销业务占比为25%。"),
        ("公司有望今年完成研发工作。", "公司今年完成研发工作。"),
        ("甲企业关联公司签署了采购订单。", "甲企业签署了采购订单。"),
        ("商家从服务少数企业发展为区域龙头。", "商家因服务少数企业发展为区域龙头。"),
    ],
)
def test_advisory_fallback_and_full_control(s, c):
    result = choose(s, c)
    assert result.action == "withhold"
    assert result == choose(s, c, exhaustive=True)
    assert (advise(s, c).action == "withhold") == (original(s, c).action == "withhold")
    assert advise(s, c, strict=True).action == "withhold"
    assert 0 <= result.span[0] < result.span[1] <= len(s)
    out = {"items": [{"text": c, "refs": ["a"]}]}
    check_result("ask", out, [{"text": s, "id": "a"}], strict_evidence=True)
    assert out["insufficient"] and not out["items"] and c not in str(out["withheld"])
    assert not out["claim_checks"]["attempts"]


def test_thin_context_never_opens_an_unbounded_check():
    source = "项目很重要。" * 200
    trace = []
    assert choose(source, "需留意项目。", trace=trace) == original(source, "需留意项目。")
    assert trace == []
