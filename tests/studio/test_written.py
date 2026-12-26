"""Dates are review hints. Written minutes and actual speech have distinct roles."""

import pytest

from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.written import dates, preview_speakers

NOTES = "# 研发例会 2026-07-12\n## 议题\n议题1：验收\n## 会议纪要\n**议题1**、验收\n汇报人：李明\n会议结论：同意试点。\n遗留问题：等待验收。\n林虹：我来整理报告。"


def test_propose_each_date_separately_and_require_new_preview(client):
    path = "/v1/studio/imports"
    raw = {"parts": [{"name": "2026_07_13_meeting.md", "content": NOTES}]}
    result = client.post(path + "/preview", json=raw).json()
    assert result["speakers"] == {"林虹": 1} and result["meeting_date"] is None
    assert result["date_hints"] == [
        {
            "part": 1,
            "file_date": "2026-07-13",
            "heading_date": "2026-07-12",
            "heading_line": 1,
            "conflict": True,
            "multiple": False,
        }
    ]
    assigned = {**raw, "meeting_date": "2026-07-12"}
    saved = {**assigned, "idempotency_key": "chosen", "preview_hash": result["preview_hash"]}
    assert client.post(path, json=saved).status_code == 409
    saved["preview_hash"] = client.post(path + "/preview", json=assigned).json()["preview_hash"]
    ident = client.post(path, json=saved).json()["meeting_id"]
    doc = client.get("/v1/studio/meetings/" + ident).json()
    assert doc["meeting_date"] == "2026-07-12" and doc["speakers"] == {"林虹": 1}
    assert doc["turns"][5]["text"] == "汇报人：李明" and not doc["turns"][5]["speaker"]
    assert doc["turns"][7]["text"].startswith("遗留问题：")
    assert all(t["quote"] == NOTES[t["char_start"] : t["char_end"]] for t in doc["turns"])


@pytest.mark.parametrize(
    "body",
    [
        "2026-01-07 之前完成验收。",
        "下次会议日期：2026-12-08",
        "会议讨论版本 2026.08.11",
        "会议时间:2026-02-30",
        "编号:2026-02-26",
        "今天讨论软件 1.10.16。",
    ],
)
def test_avoid_deadline_versions_and_invented_dates(body):
    assert dates("weekly.md", body) is None


def test_multiple_headings_do_not_silently_pick_the_first():
    h = dates("20250505-review.md", "# 2025-03-07 例会\n正文\n# 2025-03-14 例会\n第二场")
    assert h["file_date"] == "2025-05-05" and not h["heading_date"] and h["multiple"]


def test_keep_spoken_labels_and_respect_prior_explicit_user_alias():
    m, p = normalize(
        Intake(parts=[{"content": "汇报人：今天我来介绍。\n主持人：谢谢。"}, {"content": NOTES}])
    )
    d = document(m.model_dump(mode="json"), p, [])
    assert d["speakers"] == {"林虹": 1, "汇报人": 1, "主持人": 1}
    prior = [{"kind": "alias", "target": "汇报人", "value": "手动标注", "revision": 1}]
    edited = document(m.model_dump(mode="json"), p, prior)
    assert (
        edited["turns"][0]["speaker"] == "手动标注" and edited["turns"][7]["speaker"] == "手动标注"
    )
    assert m.segments[0].speaker == "汇报人"


def test_internal_citation_break_does_not_invent_a_new_person():
    body = "其" * 599 + "。" + "说明人：只是句中的标签。"
    m, p = normalize(Intake(parts=[{"content": body}]))
    d = document(m.model_dump(mode="json"), p, [])
    assert len(d["turns"]) == 2
    assert not d["speakers"] and not preview_speakers(m, p)
    assert d["turns"][1]["text"].startswith("说明人：")
