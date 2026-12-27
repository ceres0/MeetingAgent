"""Date and dimension checks in visible excerpts. Keep lookup distinct from verification."""

import pytest

from meeting_agent.studio.constraints import cautious, check_excerpt_numbers
from meeting_agent.studio.literals import absent, locations, requirements


@pytest.mark.parametrize(
    ("input_text", "expected"),
    [
        (
            "是否在 2026-04-19 向 9000 人发出通知，预算 480 万元？",
            ["2026-04-19", "9000 人", "480 万元"],
        ),
        ("3月7日15时有 1,500 人到场，时长 2 天。", ["3月7日", "1,500 人", "2 天"]),
        ("每位收入 2.5 万人民币，累计 4万人次。", ["2.5 万人民币", "4万人次"]),
        ("预计 3 个月后新增 5 名代表。", ["3 个月", "5 名"]),
        ("资金 $2.4 million, reach 340 participants.", ["$2.4 million", "340 participants"]),
        (
            "A total of 15 million people and 65 million dollars.",
            ["15 million people", "65 million dollars"],
        ),
        ("第 3 个议题、第4次会议、编号 24、2026 年、项目 12、6 周年、5 人均值", []),
        ("项目 v2.5、50% 与 30 个百分点。", ["v2.5", "50%", "30 个百分点"]),
        ("2026年2月29日，不完整日期 3月，日期 2024年2月29号。", ["2024年2月29号"]),
    ],
)
def test_amount_labels_and_calendar(input_text, expected):
    assert requirements(input_text) == expected
    assert absent(expected, [input_text]) == []


@pytest.mark.parametrize(
    ("term", "wrong"),
    [
        ("2026-04-19", "2025年4月19日"),
        ("2026-04-19", "4月19日"),
        ("2月9日", "12月9日"),
        ("9,000 人", "90,000 人"),
        ("9000人", "9000 人次"),
        ("5 万人", "5 万人民币"),
        ("480 万元", "480 亿元"),
        ("500人", "1 500 人"),
        ("500 人", "1,500 人"),
        ("3.2 万元", "13.2万元"),
        ("3.2 万元", "−3.2万元"),
        ("3 万元", "3.8万元"),
        ("$25", "$25 million"),
        ("5 million people", "5 million dollars"),
        ("100 users", "100 people"),
        ("18 个", "18 个月"),
        ("3 天", "13 天"),
    ],
)
def test_similar_quantity_is_not_evidence(term, wrong):
    assert absent([term], [wrong]) == [term]


@pytest.mark.parametrize(
    ("term", "value"),
    [
        ("12月5日", "2026年12月05号"),
        ("2026-04-09", "2026年4月9日"),
        ("2026/04/09", "2026-4-9"),
        ("9000人", "9 000 人"),
        ("9,000 人", "９０００人"),
        ("$3,000", "$3000"),
        ("HK$3,000", "HK$3 000"),
        ("1.3 万美元", "1.3万美元"),
    ],
)
def test_evidence_spans_select_the_original_characters(term, value):
    text = "📅 计划为" + value + "，待核对。"
    result = locations([term], [{"id": "t8", "text": text}])
    loc = result[0]["locations"][0]
    assert text[loc["start"] : loc["end"]] == value or text[loc["start"] : loc["end"]] == "12月05号"


def linked(q, a, *, intent="dialogue"):
    doc = {"turns": [{"id": "t1", "text": q}, {"id": "t2", "text": a}]}
    result = {
        "intent": intent,
        "items": [{"text": a, "prompt_ref": "t1", "refs": ["t2"]}],
        "total": 1,
        "insufficient": False,
    }
    return cautious(doc, q, result)


def test_verification_cannot_hide_unconfirmed_figures_behind_the_original_prompt():
    q = "是否在 2026-04-19 向 9000 人发出通知，预算 480 万元？"
    check = linked(q, "人数还在讨论。")
    assert check["insufficient"] and len(check["unmatched"]) == 3
    assert check["checked_refs"] == ["t2"] and not check["items"]
    assert not linked(q, "2026年4月19日发给了9,000人，预算480万元。")["insufficient"]
    visible = check_excerpt_numbers(q, {"items": [{"text": "预算480万元。"}]})
    assert visible["unseen_numbers"] == ["2026-04-19", "9000 人"]


def test_background_qualifies_a_paired_reply_only_and_keeps_the_warning():
    prefix = "上周有 300 人参加，现场准备了 500 份材料。"
    query = prefix + "请问下一场讲座的安排有什么不同？"
    response = "下一场讲座安排在周三，会增加现场练习。"
    r = linked(query, response)
    assert r["background_unverified"] and r["items"][0]["text"] == response
    assert r["unmatched"] == ["300 人", "500 份"]
    assert linked(query, response, intent="excerpts")["insufficient"]
    assert linked(prefix + "请核实这些数字是否属实？", response)["insufficient"]
    assert linked("“登记表”和“签到表”都显示" + query, response)["insufficient"]
    assert linked("确认是 100 人还是 500 人？", response)["insufficient"]
