"""Synthetic contrasts for relations, role, scope and mixed-verdict display."""

import pytest

from meeting_agent.studio.claim_guard import ClaimGuard, check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.meaning import meaning_issue


@pytest.mark.parametrize(
    ("quote", "claim", "reason"),
    [
        ("有成员反对。我个人认为新方案是最佳做法。", "新方案是最佳做法。", "attribution"),
        ("我个人认为新方案是最佳做法。", "发言人认为新方案是最佳做法。", None),
        ("现场设备的寿命取决于存储温度，生产批次已经记录。", "设备寿命取决于生产批次。", "binding"),
        ("设备寿命取决于存储温度。", "设备寿命取决于存储温度。", None),
        ("如果检测到 A7 异常，系统会提示。", "检测到 A7 异常时系统会提示。", None),
        ("如果检测到 A7 异常，系统会提示。", "系统会提示。", "condition"),
        ("暂定进入下一阶段，待测试组后续讨论。", "暂定进入下一阶段，待测试组讨论。", None),
        ("邮件已函送采购报告，请查照。", "邮件函请查照采购报告。", None),
        ("本人不得不接受此次调整。", "本人必须接受此次调整。", None),
        ("本人不得接受此次调整。", "本人接受此次调整。", "polarity"),
        ("优先帮助资源不足的学校与社团。", "优先帮助学校与社团。", "scope"),
        ("优先帮助资源不足的学校与社团。", "优先帮助资源不足的学校。", None),
        (
            "列出三大风险。评估三个领域，包括供货、沟通、质检。",
            "供货、沟通、质检三大风险。",
            "list_binding",
        ),
        (
            "列出三大风险。评估三个领域，包括供货、沟通、质检。",
            "评估三个领域，包括供货、沟通、质检。",
            None,
        ),
        ("如何改进流程，便于降低成本。", "改进流程实现降低成本。", "commitment"),
        ("我们希望扩大服务范围，我们会持续提供帮助，包括费用补助。", "将持续提供费用补助。", None),
    ],
)
def test_structural_contrasts(quote, claim, reason):
    assert meaning_issue(claim, [quote]) == reason


@pytest.mark.parametrize("date", ["7月9日", "7月9号", "7 月 9 號"])
def test_date_forms_accept_only_the_same_calendar_expression(date):
    line = [{"text": "演练定在" + date, "refs": ["t1"]}]
    check_values(line, {"t1": {"text": "7月9號安排演练。"}})
    with pytest.raises(AgentError):
        check_values(line, {"t1": {"text": "7月8號安排演练，9号另行通知。"}})


def test_cautions_have_an_ordinal_in_the_retained_section():
    turns = [
        {"id": "t1", "text": "评审不批准上线。"},
        {"id": "t2", "text": "仓库缺货。"},
        {"id": "t3", "text": "采购组另选供应商。"},
    ]
    result = {
        "items": [
            {"refs": ["t1"], "text": "评审批准上线。"},
            {"refs": ["t2", "t3"], "text": "仓库缺货导致采购组另选供应商。"},
            {"refs": ["t2", "t3"], "text": "缺货导致采购组另选供应商。"},
            {"refs": ["t2"], "text": "仓库缺货。"},
        ]
    }
    check_result("ask", result, turns)
    assert len(result["items"]) == 2 and result["withheld"][0]["issue"] == "polarity"
    assert [n["issue"] for n in result["withheld"]] == ["polarity", "exchange_join"]
    assert result["items"][0]["text"] == "缺货导致采购组另选供应商。"
    (caution,) = result["claim_advice"]
    assert (caution["position"], caution["section"], caution["issue"]) == (1, "items", "causal")
    assert caution["refs"] == ["t2", "t3"] and "text" not in caution


class Model:
    def __init__(self, vector):
        self.vector = vector

    def score(self, *args):
        return self.vector


def test_neutral_cannot_approve_a_decision_or_bypass_a_hard_contradiction():
    guard = ClaimGuard(Model([0.07, 0.92, 0.01]))
    src = ["项目组在会议中讨论延期条件"]
    assert guard.review("项目组讨论延期条件", src) is None
    assert guard.advice == "weak_support"
    assert guard.review("项目组讨论延期条件", src, decision=True) == "weak_support"
    hard = ClaimGuard(Model([0.99, 0.01, 0]))
    assert hard.review("已批准发布。", ["未批准发布。"]) in {"state", "polarity"}
    assert hard.calls == 0


@pytest.mark.parametrize("bad", [[0.9, 0.9, 0.9], [float("nan"), 0, 1], [-1, 1, 1], [0.5, 0.5]])
def test_bad_model_scores_are_not_new_facts(bad):
    guard = ClaimGuard(Model(bad))
    assert guard.review("双方讨论了安排", ["双方讨论后续安排"]) is None
    assert guard.failed and guard.skipped == 1
