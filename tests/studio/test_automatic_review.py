"""The current default policy, including ambiguous cases from earlier policy defects."""

import pytest

from meeting_agent.studio.automatic_review import choose
from meeting_agent.studio.claim_guard import check_result
from scripts.public_eval.confirm_report import check_version
from scripts.public_eval.transfer_report import verify


@pytest.mark.parametrize(
    ("source", "draft", "ground"),
    [
        ("工厂已基本完成设备调试工作。", "工厂已完成设备调试工作。", "route_completion_limit"),
        ("产线当前良率为82%。", "产线良率持续保持在82%。", "route_duration"),
        ("公司已累计设立8家机构。", "公司当前运营8家机构。", "route_duration"),
        (
            "该公司是本地技术最成熟的企业之一。",
            "该公司是本地技术最成熟的企业。",
            "route_superlative",
        ),
        ("我们的直观感受是行业整体增长很快。", "行业整体增长很快。", "route_observer"),
        (
            "公司介绍行业销量情况：今年汽车销量100台。",
            "公司今年汽车销量100台。",
            "route_stat_owner",
        ),
        ("业务A中设备占收入64%。", "公司订单中设备占64%。", "route_factor"),
        ("运营成本可能增加。", "运营成本增加。", "route_possibility"),
        ("公司本季度新增业务预计增长20%。", "公司本季度新增业务增长20%。", "qualifier_forecast"),
        (
            "上半年设备需求稳定，截至4月底，出货量增长10%。",
            "上半年设备出货量增长10%。",
            "route_cutoff",
        ),
    ],
)
def test_link_claims_to_a_real_unit(source, draft, ground):
    c = choose(source, draft)
    assert c.action == "withhold" and c.issue == ground
    assert c.public()["route"]["detail"]
    assert choose(source, draft, strict=True).action == "withhold"


@pytest.mark.parametrize(
    ("source", "draft"),
    [
        ("公司已基本完成培训准备工作。", "公司基本完成培训准备工作。"),
        ("公司是技术最成熟的企业之一。", "公司是技术最成熟的企业之一。"),
        ("目前公司已累计设立8家机构。", "公司累计设立8家机构。"),
        ("公司当前良率为82%。", "公司良率目前为82%。"),
        ("公司介绍行业销量情况：行业销量100台。", "行业销量100台。"),
        ("2024年新收购的星河科技发展良好。", "2024年收购的星河科技发展良好。"),
        (
            "公司已初步制定拟投项目清单，正在接洽拟投项目相关投资方。",
            "公司制定拟投项目清单并接洽投资方。",
        ),
        ("目前价格上下浮动范围均不超过20%。", "价格在基准价±20%内浮动。"),
        ("明年，公司争取业务覆盖更多区域。", "公司努力扩大业务覆盖范围。"),
        ("我们个人认为行业会出现明显变化。", "我们判断行业会出现明显变化。"),
        ("运营成本可能增加。", "运营成本仍可能增加。"),
        ("预计明年投入20万元。", "明年拟投入20万元。"),
        ("公司收入中产品占收入64%。", "公司产品占营业收入64%。"),
    ],
)
def test_review_does_not_discard_retained_qualifiers(source, draft):
    assert choose(source, draft).action != "withhold"


def test_held_answer_exposes_no_generated_wording():
    src = "目前正有序推进，已基本完成设备调试工作。"
    draft = "工厂已完成设备调试工作。"
    answer = {"items": [{"refs": ["t1"], "text": draft}]}
    check_result("ask", answer, [{"id": "t1", "text": src}])
    assert not answer["items"] and draft not in str(answer)
    assert answer["withheld"][0]["route"]["action"] == "withhold"
    assert answer["strict_evidence"] is False


def test_original_rejection_remains_a_rejection():
    check_version()
    assert not verify()["gate"]["within_two_points"]
