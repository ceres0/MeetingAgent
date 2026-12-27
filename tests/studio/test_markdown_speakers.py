"""Section labels, asides, original lines, disclosure and historical import integrity."""

import json
from types import SimpleNamespace

import pytest

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.intelligence import ToolRequest, prepare
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.operations import intake_files, submit
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document

RAW = """# 2026-04-19 · 陶艺体验课
### 青穗：
我们先检查预约卡片。
说明：只在门店试用。
> 主持笔记：最终决定开放全部名额。
    *   确保两套材料分别编号。
### 江苒：
我来整理说明，下周提交。
### 青穗：
最终决定先开放二十个名额。
### 江苒：
明天看反馈。
### 決議：
俟周末演练通过，再发布公告。"""
API = "/v1/studio/imports"


def part(body, fmt="speaker_md"):
    return {"name": "meeting.md", "format": fmt, "content": body}


def doc(*parts):
    m, p = normalize(Intake(parts=list(parts)))
    return document({**m.model_dump(), "meeting_id": "local", "source_revision": "a" * 64}, p, [])


def test_multipart_original_heading_bindings_nested_bullets_and_unassigned_decision():
    d = doc(part("序言", "text"), part(RAW.replace("\n", "\r\n")), part("另外记录。", "text"))
    assert d["title"].endswith("陶艺体验课")
    assert d["speakers"] == {"青穗": 4, "江苒": 2}
    assert d["turns"][2]["text"] == "说明：只在门店试用。"
    assert d["turns"][3]["source_line"] == 6 and d["turns"][3]["heading_line"] == 2
    assert d["turns"][3]["speaker"] == "青穗"
    assert d["turns"][-2]["decision_line"] == 13 and d["turns"][-2]["speaker"] is None
    assert "source_line" not in d["turns"][-1] and not d["turns"][-1]["speaker"]
    raw = "序言\n" + RAW.replace("\n", "\r\n") + "\n另外记录。"
    for entry in d["source_context"]:
        assert raw[entry["start"] : entry["end"]] == entry["text"]
    for t in d["turns"]:
        assert raw[t["char_start"] : t["char_end"]] == t["quote"]
    report = local_minutes(d)
    assert "开放全部名额" not in str(report)
    assert "发布公告" in str(report["questions"]) and "发布公告" not in str(report["decisions"])
    assert "开放二十" in str(report["decisions"])


def test_asides_and_code_are_not_evidence_and_missing_headings_reset():
    content = "# Document\n### Sunny:\nOpening.\n~~~\n### Wrong:\nI will send private details.\n~~~\nUnassigned.\n> I will distribute material.\n### Other:\n**Address:** keep this label.\n### Ending\nAnonymous."
    d = doc(part(content))
    assert [r["speaker"] for r in d["turns"]] == ["Sunny", None, "Other", None]
    assert d["turns"][2]["text"].startswith("**Address:")
    assert d["parts"][0]["speaker_md"]["code"] == 4
    assert not any("Wrong" in t["quote"] for t in d["turns"])
    assert "private details" not in str(local_minutes(d))
    opts = {"base_revision": 0, "source_revision": d["source_revision"]}
    a = SimpleNamespace(provider="local", endpoint="test", available=True, models=["demo"])
    for protect in (False, True):
        data = ToolRequest(**opts, tool="minutes", mask_sensitive=protect, model="demo")
        window = str(prepare(d, data, a, "test").windows)
        assert (
            "Wrong" not in window
            and "private details" not in window
            and "distribute material" not in window
        )
        assert ("Sunny" not in window) == protect
    for f in ("text", "json", "markdown"):
        p = Export(
            **opts, mask_sensitive=True, format=f, include_evidence=True, include_chapters=True
        )
        raw = export_document(d, None, [], p)["content"]
        assert "private details" not in raw and "Sunny" not in raw
        if f == "text":
            assert "[第 3 行]" in raw and "[第 11 行]" in raw


def test_known_names_appear_in_a_masked_plan_only_as_tokens_and_single_letters_are_local():
    d = doc(
        part(
            "### 我：\n我还在等回应。\n### 赵沐：\n我联系赵沐。\n### 我：\n我会提问。\n### 赵沐：\n会议结束。"
        )
    )
    req = ToolRequest(
        source_revision=d["source_revision"],
        base_revision=0,
        model="demo",
        tool="ask",
        question="赵沐的情况是？",
        mask_sensitive=True,
    )
    gateway = SimpleNamespace(provider="local", endpoint="test", models=["demo"], available=True)
    plan = prepare(d, req, gateway, "workspace")
    assert "赵沐" not in str(plan.windows) and "赵沐" not in plan.wire_question
    assert "我还在等回应。" in str(plan.windows) and "我" not in plan.masker.reverse.values()


@pytest.mark.parametrize(
    "raw",
    [
        "会议标题：日志\n正文\n",
        "### blue:\n### green:",
        "### Notes:\nNotes here.\n### Actions:\nKeep checking.",
        "### https://example.test:\nBody.\n### Speaker:\nYes.",
        "~~~\n### Fake:\nBody\n### Another:\nMore.\n~~~",
    ],
)
def test_invalid_selections_never_fall_back_silently(raw):
    with pytest.raises(SourceError, match="invalid_speaker_md"):
        normalize(Intake(parts=[part(raw)]))


def test_long_speech_and_code_like_text():
    raw = "### Alex:\n" + ("这是一段长发言。" * 210) + "\n### Beth:\n00:45:00 是记录的时钟。"
    d = doc(part(raw))
    assert len(d["turns"]) > 3
    assert all(t["heading_line"] == 1 and t["speaker"] == "Alex" for t in d["turns"][:-1])
    last = d["turns"][-1]
    assert last["start"] is None and last["text"].startswith("00:45:00")
    assert last["source_line"] == 4


def test_import_choices_and_receipts_do_not_change_plain_source(client, tmp_path):
    old = {"parts": [part(RAW, "text")]}
    p = client.post(API + "/preview", json=old).json()
    assert p["speaker_hints"][0]["distinct"] == 2 and not p["parts"][0].get("speaker_md")
    request = {**old, "preview_hash": p["preview_hash"], "idempotency_key": "raw"}
    saved = client.post(API, json=request).json()
    assert saved["created"]
    assert client.post(API, json={**request, "parts": [part(RAW)]}).status_code == 409
    path = tmp_path / "meeting.md"
    path.write_text(RAW, encoding="utf-8")
    first = submit(client, intake_files([path]), False)
    assert first["duplicate_id"] == saved["meeting_id"]
    new = intake_files([path], markdown_speakers=True)
    info = submit(client, new, False)
    assert "青穗" not in str(info) and info["heading_sources"][0]["bound"] == 6
    second = submit(client, new, True)
    assert second["created"] and not submit(client, new, True)["created"]
    assert second["meeting_id"] != saved["meeting_id"]
    endpoint = "/v1/studio/meetings/" + second["meeting_id"]
    record = client.get(endpoint).json()
    row = record["turns"][0]
    client.post(
        endpoint + "/corrections",
        json={
            "base_revision": 0,
            "source_revision": record["source_revision"],
            "kind": "alias",
            "target": "青穗",
            "value": "陈老师",
            "idempotency_key": "change",
        },
    ).raise_for_status()
    result = client.get(endpoint).json()
    assert result["turns"][0]["speaker"] == "陈老师"
    assert result["turns"][0]["heading_line"] == row["heading_line"] == 2
    assert result["source_context"] == record["source_context"]
    assert "青穗" in json.dumps(result["source_context"], ensure_ascii=False)
