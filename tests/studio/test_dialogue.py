"""Original question, direct response, corrections, and wrong-month handling."""

import pytest

from meeting_agent.studio.dialogue import scope_mismatch
from meeting_agent.studio.evidence import answer_runs
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, prepare
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def meeting(*sources):
    m, p = normalize(
        Intake(meeting_date="2025-03-17", parts=[{"content": text} for text in sources])
    )
    return document(
        {**m.model_dump(mode="json"), "source_revision": "a" * 64, "meeting_id": "m"}, p, []
    )


def ask(d, q):
    return answer(d, q, local_minutes(d))


def test_both_turns_are_visible_source_is_distinct_and_revision_is_first():
    d = meeting(
        "小明：下次培训具体安排在哪天？\n欣欣：本周五下午。\n小明：更正，下次培训改到下周一。"
    )
    r = ask(d, "下次培训具体安排在哪天？")
    assert r["intent"] == "dialogue" and [i["refs"] for i in r["items"]] == [["t3"], ["t2"]]
    assert r["items"][0]["later_change"] and all(v["prompt_ref"] == "t1" for v in r["items"])
    r = ask(d, "谁提问了下次培训具体安排在哪天？")
    assert r["intent"] == "prompt_source" and r["items"][0]["refs"] == ["t1"]
    assert "小明" in r["items"][0]["text"]


@pytest.mark.parametrize(
    "lines",
    [
        ("小明：下次培训会安排在哪天？",),
        ("小明：下次培训会安排在哪天？", "秦月：下周五。"),
        ("小明：下次培训会安排在哪天？\n小明：下次培训会仍有问题。",),
        ("小明：下次培训会安排在哪天？\n主持：下一个问题。\n秦月：下周一。",),
        ("小明：下次培训会安排在哪天？\n秦月：谁给大家发日历邀请？",),
        ("小明：下次培训会安排在哪天？\n秦月：可能还要审核一下物料。",),
        ("[09:00:00] 小明：下次培训会安排在哪天？\n[09:12:00] 秦月：下周五。",),
    ],
)
def test_does_not_treat_adjacent_noise_or_a_question_as_a_supported_answer(lines):
    result = ask(meeting(*lines), "下次培训会安排在哪天？")
    assert not result["items"] and result["insufficient"]
    assert result["related"][0]["refs"] == ["t1"]


def test_full_question_is_context_for_a_short_quoted_clause():
    d = meeting(
        "张珍：关于门店库存盘点，能介绍一下最新进展吗？谢谢。\n陈可：谢谢。\n陈可：门店库存的盘点已完成两轮。\n张珍：另外，员工考勤怎么样了？"
    )
    result = ask(d, "能介绍一下最新进展吗？")
    assert result["items"][0]["refs"] == ["t3"] and result["items"][0]["prompt_ref"] == "t1"
    assert all(t["refs"] != ["t4"] for t in result["items"])


def test_short_english_response_is_linked_and_quoted_search_can_still_find_the_prompt():
    d = meeting("Jo: Will the line open on Friday?\nAlex: Yes, the line will open on Friday.")
    assert ask(d, "Will the line open on Friday?")["items"][0]["refs"] == ["t2"]
    assert ask(d, "Who asked will the line open on Friday?")["items"][0]["refs"] == ["t1"]


@pytest.mark.parametrize(
    "prefix,wanted",
    [
        ("请看2024-02-01这场会议，", "2024-02-01"),
        ("2026年5月的发布会，", "2026-05"),
        ("在2025年3月18日的例会上，", "2025-03-18"),
        ("2024年12月评审会", "2024-12"),
    ],
)
def test_conflicting_meeting_date_cannot_trigger_cloud_or_answer_from_another_period(
    prefix, wanted
):
    d = meeting("顾然：最终决定将试点范围扩大一倍。")
    q = prefix + "试点范围有什么变化？"
    r = ask(d, q)
    assert r["period"]["requested"] == wanted and r["scanned_turns"] == 0 and not r["items"]
    req = ToolRequest(
        tool="ask",
        question=q,
        model="fixture",
        base_revision=0,
        source_revision=d["source_revision"],
    )

    class Ready:
        available = True
        models = ["fixture"]

    with pytest.raises(AgentError, match="different_meeting"):
        prepare(d, req, Ready(), "ws")


def test_event_or_forecast_is_not_a_requested_meeting_date():
    d = meeting("小李：4月的预算已经确认。")
    for q in (
        "2026年5月的预算是多少？",
        "2026年11月发车计划",
        "2025年3月会议的结论",
        "2025-03-17这场会议的决定？",
    ):
        assert not scope_mismatch(d, q)
    assert not scope_mismatch({**d, "meeting_date": None}, "2026年5月的会议决定了什么？")


def test_response_context_does_not_extend_across_speaker_or_file_changes():
    turns = [
        {"speaker": speaker, "text": text, "part": part}
        for speaker, part, text in [
            ("A", 0, "谢谢提问。"),
            ("A", 0, "背景资料。"),
            ("B", 0, "介绍计划。"),
            ("B", 1, "后续。"),
            ("B", 1, "谢谢您的提问。"),
            ("B", 1, "答复正文。"),
        ]
    ]
    assert answer_runs(turns) == [[0, 1], [2], [3], [4, 5]]


def test_matching_month_can_reuse_the_original_query_at_the_target_meeting():
    d = meeting("记者：本期门店能下单吗？\n经理：可以，试点门店均已上线。")
    q = "请看2025-03-17这场会议，本期门店能下单吗？"
    result = ask(d, q)
    assert result["intent"] == "dialogue" and result["items"][0]["refs"] == ["t2"]


def test_same_person_correcting_an_answer_is_tagged_only_once():
    d = meeting(
        "赵苒：下次培训具体安排在哪天？\n丁言：本周五下午。\n丁言：更正，下次培训改到下周一。"
    )
    r = ask(d, "下次培训具体安排在哪天？")
    assert r["items"][0]["later_change"] and [i["refs"] for i in r["items"]] == [["t3"], ["t2"]]
