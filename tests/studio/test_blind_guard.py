"""Short synthetic controls for semantic transfer. No third-party utterances here."""

import pytest

from meeting_agent.studio.claim_guard import ClaimGuard, check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.meaning import meaning_issue


@pytest.mark.parametrize(
    ("quote", "claim", "expected"),
    [
        ("项目组计划建立验收台账。", "项目组将建立验收台账。", "commitment"),
        ("团队未来会考虑加开周六专场。", "团队未来会加开周六专场。", "commitment"),
        ("团队预计上线新的导入流程。", "团队预计将上线新导入流程。", None),
        (
            "试点结束，项目组选择旧流程。两次演练都有超时。",
            "项目组选择旧流程，因为两次演练都有超时。",
            "causal",
        ),
        ("团队选择分批开放。新产线仍在检修。", "由于新产线检修，团队选择分批开放。", "causal"),
        ("因设备检修，试点暂停。", "设备检修导致试点暂停。", None),
        ("交接说明不明确，以至於新人经常误解。", "交接说明不明确导致新人误解。", None),
        ("试运行可能是缓存不足导致失败。", "试运行失败疑因缓存不足。", None),
        ("這個流程並非固定步驟。", "这个流程非固定步骤。", None),
        ("测试材料不能随便公开。", "测试材料不可公开。", "scope"),
        ("少数门店已恢复营业。", "所有门店已恢复营业。", "scope"),
        ("评审报告很快就有结果。", "评审结果将很快公布。", "publication"),
        ("评审报告很快就会公开。", "评审报告将很快公布。", None),
        ("平台已函送上季度预算调整报告。", "平台函请调整上季度预算。", "speech_act"),
        ("现场调研还没有结束，问卷已经发出。", "现场调研尚未结束，问卷已发出。", None),
        (
            "未审项目里还有未排期工作，反馈还没有发出。",
            "未审项目里还有未排期工作，反馈已经发出。",
            "state",
        ),
    ],
)
def test_relation_checks(quote, claim, expected):
    assert meaning_issue(claim, [quote]) == expected


def test_cross_turn_weak_cause_is_separate_from_a_strong_error():
    guard = ClaimGuard()
    source = ["采购价格下降。", "项目组选择年度订购。"]
    assert guard.review("采购价格下降导致项目组选择年度订购。", source) is None
    assert guard.summary()["long_uncertain"] == 1
    assert (
        guard.review(
            "采购价格下降导致项目组选择年度订购。评审批准上线。", [*source, "评审不批准上线。"]
        )
        == "polarity"
    )


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("休息 15 分鐘。", "休息15分钟。"),
        ("依照第 7 條执行。", "按第7条办理。"),
        ("用時3小時。", "用时3小时。"),
    ],
)
def test_script_alias_only_preserves_dimension(source, claim):
    check_values([{"text": claim, "refs": ["t1"]}], {"t1": {"text": source}})


@pytest.mark.parametrize("unsupported", ["15小时", "15秒", "25分钟", "15%"])
def test_aliases_do_not_weaken_units_or_value(unsupported):
    with pytest.raises(AgentError):
        check_values(
            [{"text": "用时" + unsupported, "refs": ["t1"]}], {"t1": {"text": "预计15分鐘"}}
        )


def test_quarantined_statement_stays_out_of_the_result():
    result = {
        "items": [
            {"text": "预计明年召开评审。", "refs": ["t1"]},
            {"text": "明年将召开评审。", "refs": ["t1"]},
        ]
    }
    check_result("ask", result, [{"id": "t1", "text": "团队计划明年召开评审。"}])
    assert len(result["items"]) == 1
    assert result["withheld"][0]["issue"] == "commitment"
