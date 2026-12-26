"""Compound question navigation, Cantonese requests and no-reply boundaries."""

import pytest

from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.multipart import questions, with_parts
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def meeting(*lines):
    data, parts = normalize(
        Intake(parts=[{"content": "\n".join(lines)}], meeting_date="2026-05-01")
    )
    return document(data.model_dump(mode="json"), parts, [])


def ask(d, q, **options):
    return answer(d, q, local_minutes(d), **options)


def test_respect_quotes_parentheses_and_query_string():
    assert questions("谁写了《如何排班？》？值班安排（周一？）定了吗？谢谢。") == [
        "谁写了《如何排班？》？",
        "值班安排（周一？）定了吗？",
    ]
    assert questions("看 https://example.test/p?q=x 能找到记录吗？谁值班？") == [
        "看 https://example.test/p?q=x 能找到记录吗？",
        "谁值班？",
    ]
    assert questions("「分站幾時開放？」是原問題嗎？") == []
    assert questions("可以嗎？何時？多謝。") == ["可以嗎？", "何時？"]


@pytest.mark.parametrize(
    "ending", ["？謝謝。", "？多謝。", "？謝謝局長。", "？谢谢！", "？多謝你。"]
)
def test_reply_and_short_question_never_quote_the_prompt(ending):
    q = "今次安排的運輸路線有哪些？新區站點會否延遲開放" + ending
    d = meeting("陳非：" + q, "張怡：多謝。", "張怡：新區站點已經完成驗收，今天開放。")
    for asked in [q, "新區站點會否延遲開放？"]:
        r = ask(d, asked)
        assert r["intent"] == "dialogue" and [v["refs"] for v in r["items"]] == [["t3"]]
        assert r["items"][0]["prompt_ref"] == "t1"
    assert ask(d, "誰提問了新區站點會否延遲開放？")["intent"] == "prompt_source"


@pytest.mark.parametrize(
    "new",
    [
        "請發言人介紹近期的供貨安排。",
        "其實會否拖慢供貨安排，市場關心這一點。",
        "我有兩個問題，供貨安排幾時公佈？另外還有變化。",
        "供貨安排會否受影響？想了解這一點。多謝。",
        "下一個問題。",
    ],
)
def test_a_following_question_cannot_answer_one_that_has_no_reply(new):
    q = "想問供貨安排會否推遲？多謝。"
    d = meeting("甲方：" + q, "乙方：" + new, "丙方：供貨安排暫時維持原定計劃。")
    r = ask(d, q)
    assert r["insufficient"] and not r["items"] and r["related"][0]["refs"] == ["t1"]


def test_imperative_reply_and_internal_rhetorical_question_are_not_switches():
    q = "请问门店样品什么时候可以领取？"
    d = meeting("甲方：" + q, "乙方：请你周一到门店领取样品。")
    assert ask(d, q)["items"][0]["refs"] == ["t2"]
    d = meeting("甲方：" + q, "乙方：门店能否正常开门很关键。门店样品周二可领取。")
    assert ask(d, q)["items"][0]["refs"] == ["t2"]


def test_mixed_meeting_queries_are_not_combined():
    d = meeting("甲方：门店库存计划安排在周一。")
    r = ask(d, "门店库存计划安排在哪天？2026年6月的会议，库存计划有何变更？")
    assert r["insufficient"] and r["mixed_scope"] and not r["items"]
    assert len(r["question_parts"]) == 2
    assert all(not p["refs"] for p in r["question_parts"])


def test_question_navigation_is_bounded_and_does_not_enlarge_the_answer():
    d = meeting("甲方：门店库存计划安排在周一。")
    r = ask(d, "门店库存计划定了吗？" * 10)
    assert len(r["question_parts"]) == 8 and r["omitted_parts"] == 2
    assert len(r["items"]) <= 1


def test_unfinished_literal_gets_context_warning():
    d = meeting("江文：關於倉儲價格事宜……", "方琪：下一題。")
    assert ask(d, "關於倉儲價格事宜……")["unfinished_quote"]


def test_lead_retains_missing_parts_and_never_crosses_a_required_literal_in_strict_mode():
    q = (
        "門店盤點和冷鏈倉儲的交接安排已經準備了很久，現場有沒有收到申請，新的合作單位今年會否參與門店盤點？"
        "另外，旅客對線上指引的反饋何時匯總，社區後續還會在哪幾個地點舉辦不同主題的活動？"
    )
    d = meeting("甲方：門店盤點和冷鏈倉儲的交接安排今天確認。", "乙方：明天再聊其他事項。")
    weak = {
        "items": [],
        "related": [{"refs": ["t1"], "text": "相关内容"}],
        "intent": "excerpts",
        "retrieval": "lexical",
        "insufficient": True,
    }
    r = with_parts(d, q, weak, strict=False)
    assert r["partial_excerpt"] and len(r["items"]) == 1
    assert [p["refs"] for p in r["question_parts"]] == [["t1"], []]
    assert with_parts(d, "SDK " + q, weak, strict=True)["insufficient"]
    assert with_parts(d, q, {**weak, "retrieval": "semantic"}, strict=False)["insufficient"]
