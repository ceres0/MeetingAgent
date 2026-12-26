"""The source of each overview item must be available to the user."""

from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def meeting(*lines):
    m, p = normalize(Intake(parts=[{"content": "\n".join(lines)}]))
    return document(m.model_dump(mode="json"), p, [])


def test_long_discussion_skips_greetings_and_preserves_latest_change():
    d = meeting(
        "主持：欢迎大家参加今天的新闻发布会，感谢各位朋友到场。",
        "主持：谢谢大家，接下来有请下一位介绍情况。",
        *[
            f"林凌：配电设备的关键问题是容量不足，第{i}组需要先补齐负载数据再做评估。"
            for i in range(30)
        ],
        "顾然：最终决定把配电设备改造推迟到下周一，预计周五复核容量。",
    )
    m = local_minutes(d)
    assert 1 <= len(m["summary"]) <= 3
    assert any("改造推迟" in a["text"] for a in m["summary"])
    assert not any("欢迎" in a["text"] or "谢谢" in a["text"] for a in m["summary"])
    assert len(" ".join(a["text"] for a in m["summary"])) <= 420
    catalog = {t["id"]: t["text"] for t in d["turns"]}
    assert all(a["text"] in catalog[a["refs"][0]] for a in m["summary"])
    assert answer(d, "会议摘要", m)["items"] == m["summary"]


def test_formal_intro_survives_an_unrelated_repetitive_floor():
    d = meeting(
        "Thank you. We now begin.",
        "An ordinance amending the long-term city investment policy was read into the record.",
        *[
            "The budget committee will consider the proposed committee budget and plan for the next year."
            for _ in range(24)
        ],
    )
    items = local_minutes(d)["summary"]
    assert items[0]["refs"] == ["t2"] and items[0]["text"].startswith("An ordinance")
    assert len({a["text"] for a in items}) == len(items)
    assert len(" ".join(a["text"] for a in items)) <= 700


def test_retracted_task_is_not_repeated_as_current():
    d = meeting(
        "罗杰：我负责提交试点方案，明天完成。",
        *(["主持：接下来请大家介绍试点方案的主要优势。"] * 36),
        "罗杰：取消提交试点方案，后续工作以新的调整安排为准。",
    )
    m = local_minutes(d)
    assert not m["actions"]
    assert not any("t1" in i["refs"] for i in m["summary"])


def test_short_agenda_is_consistent_and_does_not_hide_decisions():
    d = meeting(
        "郭淼：今天评审新套餐，重点是价格策略和补贴。",
        "郭淼：我们决定保留优惠。",
        "董然：正式决定延长补贴。",
        "郭淼：最终决定加码试点。",
    )
    m = local_minutes(d)
    assert m["summary"][0]["refs"] == ["t1"] and len(m["decisions"]) == 3
