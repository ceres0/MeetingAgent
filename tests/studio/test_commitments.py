import pytest

from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def parse(text):
    meeting, parts = normalize(
        Intake(
            parts=[{"content": text}], meeting_date="2026-12-23", meeting_timezone="Asia/Shanghai"
        )
    )
    doc = document(meeting.model_dump(mode="json"), parts, [])
    return doc, local_minutes(doc)


def test_correction_keeps_previous_support_and_only_changes_target():
    doc, m = parse(
        "许可：我负责整理价格表，明天交付。\n林可：我来打印材料。\n许可：更正，整理价格表改到下周一。"
    )
    assert len(m["actions"]) == 2
    action = next(a for a in m["actions"] if a["owner"] == "许可")
    assert action["refs"] == ["t1", "t3"] and action["due_date"] == "2026-12-28"
    assert m["actions"][0]["owner"] == "林可"


def test_two_independent_promises_followed_by_ambiguous_deadline():
    _, m = parse("兰文：我负责整理价目表，张童负责重写回访记录。\n兰文：这项任务截止到本周五。")
    assert len(m["actions"]) == 2
    assert all(a["due_date"] is None for a in m["actions"])
    assert m["questions"][0]["refs"] == ["t2"]


def test_no_cross_speaker_transfer_on_bare_reference():
    _, m = parse("高鸣：我负责收集样本。\n严行：这项任务截止到明天。")
    assert m["actions"][0]["due_date"] is None


def test_ambiguous_question_requires_a_choice_then_scopes_to_it():
    doc, m = parse("李文：报告由我整理，10 月 3 日交付。\n陈文：清单我来写，12 月 24 日前完成。")
    result = answer(doc, "那份文件什么时候交？", m)
    assert result["intent"] == "clarify" and len(result["items"]) == 2
    chosen = answer(doc, "写清单什么时候交？", m)
    assert len(chosen["items"]) == 1 and "2026-12-24" in chosen["items"][0]["text"]


@pytest.mark.parametrize(
    "text",
    ["林园：假设由文可负责交接。", "林园：由我负责的工作已验收。", "主持：建议取消测试安排。"],
)
def test_non_actionable_statements(text):
    assert not parse(text)[1]["actions"]


def test_two_selections_from_one_turn_have_distinct_anchors(client):
    raw = {"parts": [{"content": "林溪：我负责整理方案，陈敬负责更新指南。"}]}
    preview = client.post("/v1/studio/imports/preview", json=raw).json()
    saved = client.post(
        "/v1/studio/imports",
        json={**raw, "preview_hash": preview["preview_hash"], "idempotency_key": "dual"},
    ).json()
    path = "/v1/studio/meetings/" + saved["meeting_id"]
    doc = client.get(path).json()
    assert len(doc["minutes"]["actions"]) == 2
    plan = {
        "base_revision": 0,
        "source_revision": doc["source_revision"],
        "items": [
            {"title": a["text"], "phrase": a["text"], "owner": a["owner"], "refs": a["refs"]}
            for a in doc["minutes"]["actions"]
        ],
    }
    preview = client.post(path + "/tasks/preview", json=plan).json()
    receipt = client.post(
        path + "/tasks",
        json={**plan, "decision": "approve", "preview_hash": preview["preview_hash"]},
    )
    assert receipt.status_code == 200 and receipt.json()["created"] == 2
    tasks = client.get("/v1/product/tasks").json()
    assert tasks[0]["source_action_id"] != tasks[1]["source_action_id"]
