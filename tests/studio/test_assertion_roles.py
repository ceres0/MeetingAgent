"""Third-generation grounding checks use only synthetic statements."""

import pytest

from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.meaning import meaning_issue


@pytest.mark.parametrize(
    ("quote", "claim", "reason"),
    [
        ("主任，我建议延后展览开幕日期。", "主任建议延后展览开幕日期。", "addressee"),
        ("经理、组长，我想尽早完成报销流程。", "组长要求尽早完成报销流程。", "addressee"),
        ("组长，我听到经理建议先完善验收流程。", "经理建议先完善验收流程。", None),
        ("主任提出完善发票登记流程。", "主任建议完善发票登记流程。", None),
        ("我认为应该先核对开票份数。", "会议决定先核对开票份数。", "collective"),
        ("会议决定先复查清单，我同意这个安排。", "会议决定先复查清单。", None),
        ("我们兩個禮拜前组织了交流活动。", "提前两周组织了交流活动。", "time_role"),
        ("三天前已寄出验收记录。", "提前3天寄出验收记录。", "time_role"),
        ("两周前提交材料，比计划提前两周。", "比计划提前两周提交材料。", None),
        ("集团旗下云海公司长期提供物流服务。", "集团长期提供物流服务。", "organization"),
        ("集团旗下云海公司长期提供物流服务。", "云海公司长期提供物流服务。", None),
        ("这次调整对效率有所影响。", "这次调整对效率产生不利影响。", "judgment"),
        ("这次调整对效率产生不利影响。", "这次调整不利于效率。", None),
        ("我们致力于成为一流培训机构。", "我们成为一流培训机构。", "commitment"),
        ("我们致力于成为一流培训机构。", "我们希望成为一流培训机构。", None),
        ("二号通道不一定是最快的方案。", "二号通道不一定是快的方案。", "degree"),
        ("这套方案应该保留试用环节。", "这套方案应该保留试用环节。", None),
        ("资料已经提交，可能要等下周才能复核。", "下周会通过复核。", "condition"),
    ],
)
def test_speakers_and_time_relations(quote, claim, reason):
    assert meaning_issue(claim, [quote]) == reason


def check(source, draft):
    return check_values([{"text": draft, "refs": ["t"]}], {"t": {"text": source}})


@pytest.mark.parametrize(
    "source,claim",
    [
        ("本月运费同比为-5%。", "本月运费下降5%。"),
        ("北区、南区的出货量变化分别是-4.2%、7.5%。", "北区出货量下降4.2%。"),
        ("北区、南区出货量变化分别为-4.2%、7.5%。", "北区、南区出货量分别下降4.2%、增长7.5%。"),
        ("订购量变动−6％。", "订购量降低6%。"),
        ("发货量同比为-3.7‰。", "发货量下滑3.7‰。"),
    ],
)
def test_same_signed_change_is_not_a_different_number(source, claim):
    check(source, claim)


@pytest.mark.parametrize(
    "source,claim",
    [
        ("北区运费同比为-5%。", "南区运费下降5%。"),
        ("北区运费同比为-5%。", "北区运费下降到5%。"),
        ("北区运费同比为-5%。", "北区运费上升5%。"),
        ("北区运费同比为-5%。", "北区运费下降5‰。"),
        ("北区运费为-5%。", "北区运费下降5%。"),
        ("北区运费同比为-5%。", "北区运费没有下降5%。"),
        ("北区运费同比为-5%。", "北区运费下降了5.5%。"),
        ("北区运费同比为-5%。", "北区运费降至5%。"),
        ("北区、南区的出货量变化分别是-4.2%、7.5%。", "南区出货量下降4.2%。"),
        ("北区、南区出货量变化分别为-4.2%、7.5%。", "北区、南区出货量分别增长7.5%、下降4.2%。"),
        ("东区、西区的库存率分别是5%、8%。", "东区、西区库存率分别增长5%、增长8%。"),
        ("东区、西区的库存率变化分别是5%、8%。", "东区、西区库存率分别上涨8%、上涨5%。"),
    ],
)
def test_different_metric_sign_position_or_unit_cannot_be_whitelisted(source, claim):
    with pytest.raises(AgentError):
        check(source, claim)


def test_warning_is_not_a_pass_for_a_separate_contradiction():
    quote = "调价前仍未批准采购。库房已腾空。新设备已经运出。"
    result = {
        "items": [
            {"text": "腾空库房导致新设备运出。", "refs": ["t1"]},
            {"text": "腾空库房导致新设备运出。已经批准采购。", "refs": ["t1"]},
        ]
    }
    check_result("ask", result, [{"id": "t1", "text": quote}])
    assert len(result["items"]) == 1
    assert result["claim_advice"][0]["issue"] == "causal"
    assert result["withheld"][0]["issue"] in {"polarity", "state"}
