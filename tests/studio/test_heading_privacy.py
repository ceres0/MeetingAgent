"""Keep historical heading labels out of masked material without asserting speaker identity."""

import json
from types import SimpleNamespace

import pytest

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.intelligence import ToolRequest, prepare
from meeting_agent.studio.masking import DisclosureMask
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def old():
    s = (
        "# 周会\n### 蓝弦：\n\n蓝弦会检查内部草稿。\n\n### Lou Bell:\n"
        "Lou Bell plans to check the rollout.\n### 蓝弦：\n好的。\n### Lou Bell:\n"
        "Please confirm.\n### 河岸代号\n\n河岸代号在此补充意见。\n### 我：\n我想问部署情况。"
    )
    m, p = normalize(Intake(parts=[{"name": "test.md", "content": s}]))
    return document({**m.model_dump(), "meeting_id": "fixture", "source_revision": "e" * 64}, p, [])


@pytest.mark.parametrize("mode", ["ask", "minutes", "verify"])
def test_preflight_and_wire_do_not_treat_inferred_titles_as_owners(mode):
    d = old()
    data = (
        {"question": "蓝弦和 Lou Bell 在何处提到河岸代号？"}
        if mode == "ask"
        else ({"draft": "蓝弦与河岸代号将通知 Lou Bell。"} if mode == "verify" else {})
    )
    api = SimpleNamespace(available=True, provider="fake", endpoint="local", models=["demo"])
    plan = prepare(
        d,
        ToolRequest(
            base_revision=0,
            source_revision=d["source_revision"],
            model="demo",
            tool=mode,
            mask_sensitive=True,
            **data,
        ),
        api,
        "workspace",
    )
    assert plan.masker.reverse == {}
    for val in (plan.preview["disclosure"], [plan.wire_question, plan.wire_claims, plan.windows]):
        text = json.dumps(val, ensure_ascii=False).casefold()
        assert not any(s in text for s in ("蓝弦", "lou bell", "河岸代号", "### 我"))
        assert "我想问部署情况。" in text
    assert not d["speakers"] and any("蓝弦" in t["quote"] for t in d["turns"])


@pytest.mark.parametrize("kind", ["markdown", "text", "json"])
def test_original_saved_content_stays_intact(kind):
    d = old()
    options = Export(
        format=kind,
        base_revision=0,
        source_revision=d["source_revision"],
        include_evidence=True,
        include_chapters=True,
        mask_sensitive=True,
    )
    out = export_document(d, None, [], options)["content"].casefold()
    assert not any(s in out for s in ("蓝弦", "lou bell", "河岸代号", "### 我"))
    assert all(not t["edited"] for t in d["turns"])
    assert "蓝弦" in str(d["turns"])


@pytest.mark.parametrize(
    "text",
    [
        "### 甲乙：",
        "## 甲乙:",
        "### **甲乙：**",
        "### 甲乙： ###",
        "   #### 甲乙:",
        "### __甲乙__:",
    ],
)
def test_common_decoration(text):
    source = [{"id": "t1", "text": text}]
    redactor = DisclosureMask(source, "", "", [])
    assert "甲乙" not in redactor.text(text + "\n甲乙正在演示。")


def test_single_letters_and_agenda_labels_do_not_remove_ordinary_context():
    source = [
        {"id": "t1", "text": "### 问："},
        {"id": "t2", "text": "### A:"},
        {"id": "t3", "text": "### 会议："},
    ]
    redactor = DisclosureMask(source, "", "", [])
    value = "A concern about a release. 本次会议我想问下安排。"
    assert redactor.text(value) == value
    assert all("〔已遮盖〕" in v["text"] for v in redactor.rows(source))


def test_names_before_correction_and_new_draft_heading_do_not_enter_another_project():
    value = "远岚需要通知星涧。"
    rows = [{"text": "### 项目甲：", "quote": "### 远岚：", "id": "t1"}]
    guard = DisclosureMask(rows, "", "## 星涧：\n" + value, [])
    assert all(v not in guard.text("项目甲。" + value) for v in ("远岚", "星涧", "项目甲"))
    assert DisclosureMask([], "", "", []).text(value) == value
