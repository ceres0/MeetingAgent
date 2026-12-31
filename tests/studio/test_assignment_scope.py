"""A scope modifier belongs to the assignment, including when a colleague reports it."""

import pytest

from meeting_agent.studio.minutes import action_for, split_promises
from tests.studio.test_actions import seed


def candidates(text):
    return [
        (value["owner"], value["text"])
        for span in split_promises(text)
        if (
            value := action_for(
                span,
                {"speaker": "赵妍", "id": "t1"},
                {"meeting_date": "2027-01-01", "meeting_timezone": "Asia/Shanghai"},
            )
        )
    ]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("质控组调整了验收流程，仓储组只负责记录到货时间。", [("仓储组", "记录到货时间")]),
        ("我仅负责整理供应商意见。", [("赵妍", "整理供应商意见")]),
        ("陈宁只负责核对样本，赵亮仅负责提交报告。", [("陈宁", "核对样本"), ("赵亮", "提交报告")]),
        ("财务团队仅负责复核报告。", [("财务团队", "复核报告")]),
        ("陈宁负责更新不负责发货的商家名单。", [("陈宁", "更新不负责发货的商家名单")]),
        ("采购不负责送货，陈宁只负责质检。", [("陈宁", "质检")]),
        ("验收组不负责发货。", []),
        ("由陈宁不负责核对。", []),
        ("供应商未负责交货。", []),
        ("我没有负责交付。", []),
        ("我只负责提交吗？", []),
    ],
)
def test_action_scope(text, expected):
    assert candidates(text) == expected


def test_imported_assignment_keeps_source_and_does_not_auto_publish(client):
    _, doc = seed(
        client,
        "运营部：质控组调整了到货验收流程，仓储组只负责记录到货时间。\n质控组：售后部不负责通知供应商。",
    )
    actions = doc["minutes"]["actions"]
    assert [(a["owner"], a["text"], a["refs"]) for a in actions] == [
        ("仓储组", "记录到货时间", ["t1"])
    ]
    assert "只负责" in doc["turns"][0]["text"]
    assert client.get("/v1/product/tasks").json() == []
