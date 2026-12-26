"""Verify the displayed passage, not a model response or uncited transcript."""

import pytest

from meeting_agent.studio.constraints import cautious
from meeting_agent.studio.evidence import EvidenceIndex
from meeting_agent.studio.literals import absent, literal_requirements, locations
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def imported(lines):
    packet, parts = normalize(Intake(parts=[{"content": "\n".join(lines)}]))
    return document(packet.model_dump(mode="json"), parts, [])


def show(doc, question, ids=None):
    items = [
        {"refs": [t["id"]], "text": t["text"]}
        for t in doc["turns"]
        if ids is None or t["id"] in ids
    ]
    return cautious(
        doc,
        question,
        {"intent": "excerpts", "items": items, "insufficient": False, "total": len(items)},
    )


@pytest.mark.parametrize(
    ("wanted", "wrong"),
    [
        ("5%", "0.5%"),
        ("5%", "-5%"),
        ("5%", "−5 %"),
        ("-5%", "5%"),
        ("2.3", "v2.3"),
        ("v2.3", "v2.3.0"),
        ("2.3", "2.30"),
        ("2.3", "2.3 %"),
        ("#207", "#2070"),
        ("5%", "15%"),
        ("3.0", "2.3.0"),
        ("35%", "1,035%"),
    ],
)
def test_do_not_credit_partial_numbers_or_versions(wanted, wrong):
    assert absent([wanted], [wrong]) == [wanted]


def test_span_positions_in_original_after_unicode_expansion_and_emoji():
    text = "🙂 ㍿ 同步ＳＤＫ，覆盖 ５ ％。"
    hits = locations(literal_requirements("SDK 覆盖 5% 还是 10%？"), [{"id": "t1", "text": text}])
    assert [v["term"] for v in hits] == ["SDK", "5%", "10%"]
    assert hits[-1]["locations"] == []
    assert [text[loc["start"] : loc["end"]] for row in hits for loc in row["locations"]] == [
        "ＳＤＫ",
        "５ ％",
    ]


def test_literal_month_and_percentage_never_use_a_sixth_or_superseded_source():
    doc = imported([f"林仙：第{i}轮发版正常。" for i in range(1, 6)] + ["田丰：覆盖 72%。"])
    doc["turns"][0].update(original_text="覆盖 72%。", edited=True)
    result = show(doc, "发版覆盖 72% 吗？")
    assert result["checked_refs"] == [f"t{i}" for i in range(1, 6)]
    assert result["literal_checks"] == [{"term": "72%", "locations": []}]
    assert result["unmatched"] == ["72%"]


def test_question_without_a_reply_is_not_its_own_corroboration():
    question = "灰度发布的最新比例是不是 25%？"
    doc = imported(["周宁：" + question])
    r = answer(doc, question, local_minutes(doc), strict=True)
    assert r["insufficient"] and r["related"] and not r["checked_refs"]
    assert not r["literal_checks"][0]["locations"]


def test_literal_limit_is_not_silent():
    q = "灰度覆盖范围 " + "、".join(f"{i}%" for i in range(1, 15)) + "？"
    r = show(imported([q[:-1] + "。"]), q)
    assert r["insufficient"] and r["unchecked_count"] == 2 and len(r["literal_checks"]) == 12


LONG = "计划探索新的线下渠道、市场试点、合作团队、客户满意度、产品分层等方案，请问仓库盘点和促销活动在本季度有没有更完整的安排？"


def test_joined_coverage_requires_one_speaker_one_file_and_visible_uninterrupted_turns():
    d = imported(["林仙：计划探索新的线下渠道。", "林仙：仓库盘点和促销活动。"])
    result = show(d, LONG)
    assert result["joint_refs"] == ["t1", "t2"] and not result["insufficient"]
    assert show(d, LONG + "“版本编号”")["insufficient"]
    for override in [
        {"speaker": "张三"},
        {"part": 1},
        {"topic": "另一件事"},
        {"text": "仓库盘点和促销活动？"},
    ]:
        copy = {**d, "turns": [d["turns"][0], {**d["turns"][1], **override}]}
        assert show(copy, LONG)["insufficient"]
    d = imported(["林仙：计划探索新的线下渠道。", "林仙：休息。", "林仙：仓库盘点和促销活动。"])
    assert show(d, LONG, {"t1", "t3"})["insufficient"]


def test_background_is_disclosed_and_a_question_to_confirm_it_remains_blocked():
    d = imported(["董娜：智能设备巡检和物料补发工作按计划进行。"])
    intro = "上周的《春季计划》和《采购通告》都提到进一步完善仓储基础设施建设。"
    question = "请问智能设备巡检和物料补发工作现在做得如何？"
    r = show(d, intro + question)
    assert r["background_unverified"] and not r["insufficient"]
    assert r["unmatched"] == ["春季计划", "采购通告"]
    assert show(d, intro + question + "请确认是否属实。")["insufficient"]


def test_a_distinct_local_lead_is_one_excerpt_and_never_changes_the_shared_search_gate():
    q = "刚才发言涉及财务预算和市场调研。请问蓝图迁移回滚演练现在进展到哪个阶段？"
    lines = [
        "小组已经完成了蓝图迁移回滚演练，压测报告明天出。",
        "我们还要看看本周的周报。",
        "审批通过。",
        "明天修复回归问题。",
        "财务报销找我。",
    ]
    d = imported(lines)
    assert not EvidenceIndex(d["turns"]).search(q)
    # One long name supplied all the unique bigrams. Keep it as a lead only.
    old = answer(d, q, local_minutes(d))
    assert old["insufficient"] and old["related"] and not old.get("focused_lead")
    q = "刚才发言涉及财务预算和市场调研。请问蓝图迁移、回滚演练和压测报告现在进展到哪个阶段？"
    lines[0] = "蓝图迁移已经完成，回滚演练通过。压测报告明天出。"
    d = imported(lines)
    r = answer(d, q, local_minutes(d))
    assert r.get("focused_lead") and len(r["items"]) == 1 and r["items"][0]["refs"] == ["t1"]
    for variant in [[*lines, lines[0]], [lines[0][:-1] + "？", *lines[1:]]]:
        d = imported(variant)
        assert not answer(d, q, local_minutes(d)).get("focused_lead")
