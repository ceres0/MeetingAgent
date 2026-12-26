"""A raw transcript must not turn a speech fragment into a named assignment."""

import json

import pytest

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def recording(lines, updates=None):
    v = {
        "studio_audio": "v1",
        "mode": "auto",
        "duration": len(lines) * 4.0,
        "cues": [{"text": text, "start": i * 4, "end": i * 4 + 3} for i, text in enumerate(lines)],
    }
    m, p = normalize(
        Intake(
            meeting_date="2026-04-17",
            meeting_timezone="Asia/Shanghai",
            parts=[{"format": "json", "content": json.dumps(v, ensure_ascii=False)}],
        )
    )
    d = document({**m.model_dump(mode="json"), "source_revision": "a" * 64}, p, updates or [])
    return d, local_minutes(d)


@pytest.mark.parametrize("text", ["我来统计。", "我来整理一下。", "我来询问呀，", "我来复核。"])
def test_bare_predicates_stay_available_to_review(text):
    doc, m = recording([text])
    assert not m["actions"]
    assert m["recording_checks"] == [{"ref": "t1", "kind": "incomplete_object"}]
    assert doc["turns"][0]["text"] == text
    assert not any("owner" in r for r in m["recording_checks"])


def test_action_mentions_need_support_on_the_actual_citation():
    d, m = recording(
        ["周宁负责整理报名表。", "我来更新项目清单。"],
        [{"kind": "speaker", "target": "t2", "value": "周宁", "revision": 1}],
    )
    assert m["recording_checks"] == [{"ref": "t1", "kind": "check_owner"}]
    assert len(m["actions"]) == 1 and m["actions"][0]["refs"] == ["t2"]
    assert m["actions"][0]["owner"] == "周宁"
    reply = answer(d, "谁负责哪些行动？", m)
    assert all("t1" not in v["refs"] for v in reply["items"])
    out = export_document(
        d, None, [], Export(source_revision="a" * 64, base_revision=1, format="markdown")
    )
    assert "录音线索待复听" not in out["content"]


def test_complete_first_person_task_never_invents_a_name_and_keeps_due_date():
    doc, m = recording(["我来整理门店调查材料，明天提交。"])
    action = m["actions"][0]
    assert action["from_recording"] and not action["owner"]
    assert action["due_date"] == "2026-04-18"
    assert not doc["speakers"]


def test_text_edit_alone_is_not_speaker_confirmation():
    _, before = recording(
        ["周宁负责整理报名表。"],
        [{"kind": "text", "target": "t1", "value": "周宁负责整理两份报名表。", "revision": 1}],
    )
    assert not before["actions"] and before["recording_checks"][0]["kind"] == "check_owner"
    _, after = recording(
        ["周宁负责整理报名表。"],
        [{"kind": "speaker", "target": "t1", "value": "周宁", "revision": 1}],
    )
    assert after["actions"][0]["owner"] == "周宁" and not after.get("recording_checks")


def test_ordinary_text_contract_has_no_new_audio_gate():
    m, parts = normalize(Intake(parts=[{"content": "周宁负责整理报名表。"}]))
    result = local_minutes(document(m.model_dump(mode="json"), parts, []))
    assert result["actions"][0]["owner"] == "周宁"
    assert "from_recording" not in result["actions"][0] and "recording_checks" not in result
