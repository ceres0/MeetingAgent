"""Contrasts constructed independently of the real-data denominators."""

import json

import pytest

from meeting_agent.studio.claim_guard import ClaimGuard, check_result
from meeting_agent.studio.evidence_router import choose
from meeting_agent.studio.route_checks import investigate


@pytest.mark.parametrize(
    ("source", "claim", "tool", "marker"),
    [
        ("公司去年归母净利润为8亿元。", "公司去年净利润8亿元。", "metric", "归母"),
        ("归属于母公司股东的净亏损约3亿元。", "净亏损约3亿元。", "metric", "归属于母公司股东"),
        ("归属于上市公司股东的净资产3亿元。", "净资产3亿元。", "metric", "归属于上市公司股东"),
        ("本季营业总收入6亿元，归母净利润为2亿元。", "营收6亿元，净利润2亿元。", "metric", "归母"),
        ("工厂规划业务包括总装、维修与巡检。", "工厂业务包括总装、维修与巡检。", "event", "规划"),
        ("运营中心拟在厦门增设服务窗口。", "运营中心在厦门增设服务窗口。", "event", "拟"),
        ("公司尝试提升调度平台的性能。", "公司提升调度平台的性能。", "event", "尝试"),
        ("新工艺可有效降低返工次数。", "新工艺降低了返工次数。", "event", "可有效"),
        ("预计本季度营业收入增长18%。", "本季度营业收入增长18%。", "event", "预计"),
        ("公司去年阶段性业务调整未能扩大销量。", "公司业务调整未能扩大销量。", "event", "阶段性"),
        ("新工艺可缩短30%的加工时间。", "新工艺缩短30%的加工时间。", "quantity", "可缩短"),
        ("交货时间可达6-8个月。", "交货时间达6-8个月。", "quantity", "可达"),
        ("检测寿命可以提高一倍。", "检测寿命提高一倍。", "quantity", "可以提高"),
        ("本款仪器X2（暂定名）用于冷库。", "本款仪器X2用于冷库。", "specificity", "暂定名"),
        ("过去几年，服务次数增加。", "过去三年服务次数增加。", "specificity", "过去几年"),
        ("仓库至少接收150件。", "仓库接收150件。", "quantity", "至少"),
        ("设备单价近3万元。", "设备单价3万元。", "quantity", "近"),
        ("公司致力于提升经营效率。", "公司提升经营效率。", "event", "致力于"),
        ("设备成本不超过3万元。", "设备成本3万元。", "quantity", "不超过"),
    ],
)
def test_identifiable_change_can_trigger_route(source, claim, tool, marker):
    result = choose(source, claim)
    assert (result.action, result.mode, result.check) == ("withhold", "auto", tool)
    assert source[slice(*result.span)] == marker
    assert result.attempts[-1] == tool
    assert choose(source, claim, strict=True).action == "withhold"
    assert claim not in json.dumps(result.public(), ensure_ascii=False)


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("去年归母净利润8亿元，净利润也为8亿元。", "去年净利润8亿元。"),
        ("新产线可减少12%返工。", "新产线预计减少12%返工。"),
        ("新产线可减少12%返工。", "新产线能减少12%返工。"),
        ("试验周期可达6个月。", "试验周期最长6个月。"),
        ("试验周期可达6个月。", "试验周期为6个月左右。"),
        ("改进后的寿命可以提升一倍。", "寿命有望提升一倍。"),
        ("新产线可减少12%返工，其他成本下降12%。", "其他成本下降12%。"),
        ("归属于公司所有者的净利润是2亿元。", "归母净利润2亿元。"),
        ("会议提前讨论了施工计划，其他项目已结束。", "其他项目已结束。"),
        ("改进计划包括采购与装配，草案未定。", "草案仍未定。"),
        ("公司计划建设生产中心。", "公司拟建设生产中心。"),
        ("公司拟在广州开设新店。", "准备在广州开设新店。"),
        ("设备生产能力可达20台。", "设备最高生产能力20台。"),
        ("研究中心拟于7月5日披露的报告介绍了考核结果。", "考核结果见报告。"),
        ("成都中心计划建设训练基地。", "成都中心将建设训练基地。"),
        ("技术储备可改善部分材料的质量。", "技术储备可以改善材料质量。"),
        ("当前设备可达到30吨。", "设备30吨的理论产能。"),
        ("该技术可减少20%损耗。", "该技术减少20%损耗的潜力。"),
        ("公司计划建设测试中心。", "建设测试中心是公司的愿景。"),
        ("产线可提高20%的产能。", "产线提高20%的产能是预期结果。"),
        ("监管机构要求填写虚拟电厂的运行情况。", "填写虚拟电厂的运行情况。"),
        ("公司启动股票激励计划建设工作。", "公司启动股票激励工作。"),
        ("团队希望成为优秀服务商。", "团队定位为优秀服务商。"),
        ("测试系统使用模拟设备完成校准。", "系统使用模拟设备完成校准。"),
        ("公司本月计提存货跌价准备约2亿元。", "公司计提存货跌价准备2亿元。"),
        ("预计第一批在六月投产，另一批已经投产。", "另一批已经投产。"),
        ("本季度研发支出约2亿元。", "本季度研发支出约2亿元。"),
        ("", "草稿"),
        ("人员超过20人。", "超20人参会。"),
        ("近3年业务稳定。", "3年业务稳定。"),
        ("最近3年交易量增长。", "过去3年交易量增长。"),
        ("售后回访不少于125次。", "回访125次以上。"),
        ("团队计划建设联合检查中心。", "建设联合检查中心是团队的愿景。"),
        ("设备单价接近2万元。", "设备单价约2万元。"),
        ("团队接待至少10人。", "接待不低于10人。"),
        ("公司拟开展试点。" + "甲" * 600, "公司开展试点。"),
    ],
)
def test_same_basis_ambiguity_or_omission_cannot_prove_error(source, claim):
    assert choose(source, claim).action != "withhold"


def test_strict_override_and_no_evidence_quota_or_pii_in_response():
    source = "部分产品已获得安全认证。"
    claim = "产品已获得安全认证。"
    a = choose(source, claim)
    assert a.action == "remind" and a.check == "context"
    b = choose(source, claim, strict=True)
    assert b.action == "withhold" and b.mode == "strict"
    assert not choose(source, source).attempts
    assert choose(source, claim) == a


def test_stops_after_evidence_but_checks_more_than_the_first_warning():
    source = "归母净利润8亿元，设备寿命可提高一倍。"
    claim = "净利润8亿元，设备寿命提高一倍。"
    assert choose(source, claim).attempts == ("metric",)
    assert len(investigate(source, claim)[0]) >= 2
    other = "部分产品在本地销售，公司计划在上海增设营业厅。"
    answer = "产品在本地销售，公司在上海增设营业厅。"
    assert choose(other, answer).issue == "qualifier_plan"


def test_only_selected_draft_and_explicit_aggregations_keep_existing_behavior():
    source = "公司去年归母净利润8亿元。"
    claim = "公司去年净利润8亿元。"

    class Never:
        def score(self, *args):
            raise AssertionError("not needed")

    guard = ClaimGuard(Never())
    assert guard.review(claim, [source], draft_answer=True) == "measure_basis"
    assert guard.calls == 0 and not guard.failed
    assert ClaimGuard().review(claim, [source]) is None
    assert ClaimGuard().review(claim, [source, claim], draft_answer=True) is None
    turns = [{"id": "t1", "text": source}, {"id": "t2", "text": "其他事项待议。"}]
    result = {
        "items": [{"refs": ["t1"], "text": claim}, {"refs": ["t2"], "text": "其他事项待议。"}]
    }
    check_result("ask", result, turns)
    assert result["total"] == 1 and len(result["withheld"]) == 1
    assert result["withheld"][0]["route"]["mode"] == "auto"
    assert claim not in json.dumps(result, ensure_ascii=False)
