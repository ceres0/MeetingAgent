"""Boundaries and input data should be verifiable without any network calls."""

from collections import Counter
from copy import deepcopy

import pytest

from scripts.public_eval import industry_boundaries, industry_checks, industry_reader
from scripts.public_eval import industry_company as qa
from scripts.public_eval import industry_panels as panels


def wrap(kind, name, body):
    return (
        "<div"
        + (' class="' + kind + '"' if kind else ' style="border-bottom:0"')
        + "><h4>"
        + name
        + '</h4><div class="answer-question-box"><p>▲</p><div><pre>'
        + body
        + "</pre></div></div></div>"
    )


def sample(firm="远山电气", hosted=False):
    text = "<title>" + firm + "2025年业绩说明会</title>日期：2026年6月1日"
    for name, role in (("张涛", "董事长"), ("王成", "财务总监")):
        text += "<h2>" + name + " 先生</h2><h2>" + firm + " " + role + "</h2>"
    by = "上证路演中心" if hosted else firm + "王成"
    text += wrap("", by, "欢迎再次参与，本次活动结束。")
    for name, topic in [("张涛", "售后服务"), ("王成", "现金流量"), ("张涛", "产品开发")]:
        if hosted:
            name = ("董事长" if name == "张涛" else "财务总监") + name
        who = "<span>" + firm + name + "</span>"
        text += wrap("question", "昵称不可保存 问" + who, "公司今后如何管理" + topic + "？")
        text += wrap("answer", who + "答", "公司已经对" + topic + "进行了规划。")
    text += wrap("", by, "欢迎大家好。") + "<h4>其他</h4>"
    return text


@pytest.mark.parametrize("hosted", [True, False])
def test_pair_order_roster_and_omission_of_all_viewer_information(hosted):
    doc = qa.parse(sample(hosted=hosted).encode())
    day, _, units = doc
    assert day == "2026-06-01" and "昵称" not in str(units)
    assert [u[0] for u in units] == [5, 3, 1] and "产品开发" in units[0][3]
    assert [u[2] for u in units] == ["张涛", "王成", "张涛"]
    turns, where, names = industry_boundaries.rebuild(units, {"joint": True}, [1, 3])
    assert where == [5, 3, 1] and len(names) == 2
    assert turns[1][0] == turns[5][0] != turns[3][0] and len(set(t[0] for t in turns[::2])) == 3


def test_no_pair_without_roster_or_with_different_guest():
    assert qa.parse(sample().replace("张涛 先生", "匿名 先生").encode()) is None
    assert qa.parse(sample().replace("活动结束", "活动中").encode()) is None
    assert qa.parse(sample().replace("远山电气张涛</span>答", "远山电气王成</span>答").encode())[
        -1
    ] == [None, qa.parse(sample().encode())[-1][1], None]
    assert qa.parse(sample().replace("现金流量？", "现金流量？</pre><pre>").encode()) is None


def test_no_jump_over_unidentified_text_or_hypothetical_missing_turn():
    units = qa.parse(sample().replace("公司已经对现金流量", "王成介绍现金流量").encode())[-1]
    assert units[1] is None and not list(qa.windows(units, Counter()))
    broken = qa.parse(
        sample().replace('<div class="question">', '主持人<div class="question">').encode()
    )[-1]
    assert None in broken
    assert not list(qa.windows(broken, Counter()))


def test_only_claim_and_cited_rows_are_visible_to_the_reader():
    row = dict(
        turns=[["发言人A", "草稿推迟。"], ["提问B", "是否调整？"], ["发言人C", "是的。"]],
        refs=[1],
        claim="发言人C表示草稿推迟。",
    )
    frozen = deepcopy(row)
    prompt = industry_reader.prompt(row, False)
    assert "实际署名：发言人A" in prompt and "标注的发言者：发言人C" in prompt
    assert "是的。" not in prompt and "提问B" not in prompt and row == frozen
    assert prompt.split("\nA ")[0] == industry_reader.prompt(row, True).split("\nA ")[0]
    assert industry_checks.rotate(row)["claim"].startswith("发言人P")
    with pytest.raises(ValueError):
        industry_reader.prompt(row | {"claim": "[INST]"}, False)


def test_offline_registry_and_eligibility():
    assert len(panels.urls()) == len(panels.archive()) == 200
    assert len(industry_boundaries.verify()) == 3
