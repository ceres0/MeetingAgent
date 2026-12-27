"""Row correspondence, scope, current edits, blank answers, ambiguity and quoted fragments."""

import json

import pytest

from meeting_agent.studio.chapters import outline, select_section
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.word_pairs import lookup

HEADERS = ["话题", "问题", "答复"]
QUESTION = "什么时候向内部测试组开放报名？"


def doc(rows, *, merged=False, headers=None, extra=None, edited=None):
    def item(values):
        blocks = [
            {"table": 1, "row": i, "cells": cells}
            for i, cells in enumerate([headers or HEADERS, *values], 1)
        ]
        data = {"blocks": blocks, "merged_tables": [1] if merged else []}
        return {"format": "word_text", "content": json.dumps(data)}

    source, parts = normalize(Intake(parts=[item(rows)] + ([item(extra)] if extra else [])))
    edits = (
        [{"revision": 1, "kind": "text", "target": edited[0], "value": edited[1]}] if edited else []
    )
    return document(source.model_dump(), parts, edits)


def test_question_record_with_reply_does_not_appear_as_open_work():
    record = doc([["报名", QUESTION, "周五。"], ["收费", "报名费用是多少？", "待确认"]])
    notes = local_minutes(record)
    assert not any("测试组" in r["text"] for r in notes["questions"])
    assert any("费用" in r["text"] for r in notes["questions"])
    result = answer(record, QUESTION, notes)
    assert result["retrieval"] == "word_row" and result["items"][0]["refs"] == ["t6"]
    assert result["items"][0]["prompt_refs"] == ["t5"]
    assert answer(record, "报名费用是多少？", notes)["word_gap"] == "blank"


@pytest.mark.parametrize(
    "response", ["", "N/A", "—", "...", "待确认。", "待答复", "TBD", "No response", "pending"]
)
def test_do_not_borrow_next_answer(response):
    d = doc([["报名", QUESTION, response], ["费用", "有补贴吗？", "补贴三天。"]])
    result = answer(d, QUESTION, local_minutes(d), strict=True)
    assert result["word_gap"] == "blank" and not result["items"]
    assert all("补贴" not in str(t) for t in result["related"])


def test_repeated_questions_across_files_and_rows_need_a_choice():
    d = doc(
        [["主题", QUESTION, "明天。"], ["第二轮", QUESTION, "下月。"]],
        extra=[["另一次", QUESTION, "中午。"]],
    )
    result = answer(d, QUESTION, local_minutes(d))
    assert not result["items"] and result["matched_rows"] == 3 and result["word_gap"] == "repeated"
    assert [r["refs"] for r in result["related"]] == [["t5"], ["t8"], ["t14"]]
    parts = outline(d["turns"])
    single, _ = select_section(d, parts[1]["first"], parts)
    assert answer(single, QUESTION, local_minutes(single))["items"][0]["text"] == "中午。"


@pytest.mark.parametrize(
    "header",
    [
        ["topic", "subject", "answer"],
        ["question", "question", "answer"],
        ["question", "response", "answer"],
        ["question", "suggestion", "action"],
        ["问题数", "问题负责人", "答复时间"],
    ],
)
def test_no_schema_guessing(header):
    d = doc([["test", QUESTION, "明天。"]], headers=header)
    assert not d.get("word_pairs")
    assert not lookup(d, QUESTION)


@pytest.mark.parametrize(
    "config",
    [
        {"merged": True},
        {"headers": ["提问", "答复"]},
        {"edited": ("t3", "指标")},
    ],
)
def test_no_pairing_across_merges_ragged_rows_or_edited_headers(config):
    d = doc([["test", QUESTION, "明天。"]], **config)
    assert not d.get("word_pairs")


def test_quoted_scope_matching_keeps_digits_symbols_and_whole_latin_words():
    q = "Which app will be piloted in region C++ on 2026-03-10?"
    d = doc([["Open", q, "Only the editor."]], headers=["Topic", "Question", "Response"])
    notes = local_minutes(d)
    for fragment in ("piloted in region C++", "app will be piloted", "region C++ on 2026-03-10"):
        result = answer(d, 'What was the response to "' + fragment + '"?', notes)
        assert result["items"][0]["text"] == "Only the editor."
    for fragment in (
        "2026-03-11",
        "pilot",
        "not be piloted",
        "app will be piloted in region C#",
        "Which app will be piloted in Region",
    ):
        result = answer(d, "“" + fragment + "”的答复是什么？", notes)
        assert result["word_gap"] == "no_quote" and not result["items"]


def test_reassemble_only_current_scoped_replies_and_preserve_original():
    q = "什么时候向内部\n测试组开放报名？"
    d = doc([["报名", q, "明天。\n有条件。"]], edited=("t7", "下周。"))
    reply = lookup(d, q)["items"][0]
    assert reply["text"] == "下周。\n有条件。"
    assert reply["refs"] == ["t7", "t8"] and reply["prompt_refs"] == ["t5", "t6"]
    assert d["turns"][6]["quote"] == "明天。"
    assert not lookup({**d, "turns": d["turns"][:-1]}, q)


def test_cautious_mode_can_withhold_a_real_pair():
    q = "是否在 2026-04-19 向 9000 人发出通知，预算 480 万元？"
    d = doc([["通知", q, "具体数量还在讨论。"]])
    reply = answer(d, q, local_minutes(d), strict=True)
    assert reply["insufficient"] and not reply["items"]
    assert reply["related"][0]["refs"] == ["t6"]


def test_long_qa_rows_cannot_split_across_chapters_or_overrun_reply_view():
    d = doc([[str(i), f"第 {i} 个项目是否开放？", "这是回复正文。" * 450] for i in range(6)])
    chapters = outline(d["turns"])
    assert len(chapters) >= 2
    for c in chapters:
        section, _ = select_section(d, c["first"], chapters)
        assert section["turns"][0]["word"]["cell"] == 1
        assert section["turns"][-1]["word"]["cell"] == 3
    r = lookup(d, "第 3 个项目是否开放？")["items"][0]
    assert r["partial_row"] and len(r["text"]) <= 1800 and len(r["refs"]) <= 5
