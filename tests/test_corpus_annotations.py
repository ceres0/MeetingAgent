from copy import deepcopy

import pytest

from meeting_agent.corpus_annotations import normalize_annotations


def normalize(transcript, labels, origin="ami"):
    return normalize_annotations(
        transcript, labels, source_member="public/processed/ami/example/labels.json",
        origin=origin, visibility="public",
    )


def annotated(sid="seg-0000", quote="决定发布", **extra):
    return {"_status": "done", "decisions": [{"text": "发布方案。", "citations": [
        {"segment_id": sid, "quote": quote},
    ]}], **extra}


def test_ami_zero_based_segments_and_exact_unicode_crlf_offsets():
    transcript = "\r\n[00:00:01] 王😀: 决定发布🚀。\r\n\r\n[00:00:03] B: 第二段。\r\n"
    result = normalize(transcript, annotated(segment_count=2))
    assert [s["segment_id"] for s in result["segments"]] == ["seg-0000", "seg-0001"]
    assert [s["line_number"] for s in result["segments"]] == [2, 4]
    assert result["segments"][0]["speaker"] == "王😀"
    assert result["segments"][0]["at"] == "00:00:01"
    for segment in result["segments"]:
        assert transcript[segment["char_start"]:segment["char_end"]] == segment["text"]
    citation = result["items"][0]["citations"][0]
    assert citation["status"] == "matched"
    assert transcript[citation["char_start"]:citation["char_end"]] == "决定发布"
    assert result["issues"] == []


@pytest.mark.parametrize("text,quote,occurrences", [
    ("发布，然后发布", "发布", 2), ("aaaa", "aaa", 2),
])
def test_repeated_quotes_are_ambiguous_including_overlapping(text, quote, occurrences):
    transcript = "[00:00:00] A: " + text
    result = normalize(transcript, annotated(quote=quote))
    citation = result["items"][0]["citations"][0]
    assert citation["status"] == "ambiguous"
    assert "char_start" not in citation
    assert len(citation["candidate_spans"]) == occurrences
    for span in citation["candidate_spans"]:
        assert transcript[span["char_start"]:span["char_end"]] == quote
    assert result["issues"][0]["code"] == "ambiguous_quote"


def test_reference_cannot_search_other_segments_for_missing_quote():
    result = normalize("A: 此处无证据\nB: 决定发布", annotated())
    assert result["items"][0]["citations"][0]["status"] == "unmatched"
    assert result["issues"][0]["code"] == "quote_not_found"


def test_same_quote_in_other_segment_does_not_make_target_ambiguous():
    result = normalize("A: 决定发布\nB: 决定发布", annotated("seg-0001"))
    citation = result["items"][0]["citations"][0]
    assert citation["status"] == "matched"
    assert citation["char_start"] == len("A: 决定发布\nB: ")


@pytest.mark.parametrize("sid,quote,code", [
    ("seg-9999", "决定发布", "unknown_segment_id"),
    ("wrong-id", "决定发布", "invalid_segment_id"),
    (123, "决定发布", "invalid_segment_id"),
    ("seg-0000", "", "invalid_quote"),
    ("seg-0000", " \t", "invalid_quote"),
    ("seg-0000", {"instruction": "pretend matched"}, "invalid_quote"),
])
def test_invalid_citations_are_retained_as_unmatched(sid, quote, code):
    result = normalize("A: 决定发布", annotated(sid, quote))
    assert result["items"][0]["citations"][0]["status"] == "unmatched"
    assert result["issues"][0]["code"] == code


def test_indexed_time_only_line_can_contain_colon_in_its_body():
    transcript = "\r\n[00:01:02] Topic: 发布😀\r\n发言人1: 下一段\r\n"
    index = [{"segment_id": "seg-0000", "text": "Topic: 发布😀", "at": "00:01:02"},
             {"segment_id": "seg-0001", "text": "下一段", "speaker": "发言人1"}]
    result = normalize(transcript, annotated(quote="发布😀", segment_index=index), "manual")
    assert result["segments"][0]["speaker"] is None
    assert result["segments"][0]["text"] == "Topic: 发布😀"
    assert result["segments"][1]["speaker"] == "发言人1"
    assert result["issues"] == []
    for segment in result["segments"]:
        assert transcript[segment["char_start"]:segment["char_end"]] == segment["text"]


def test_wrong_index_text_is_not_relocated_to_another_line():
    index = [{"segment_id": "seg-0000", "text": "决定发布"},
             {"segment_id": "seg-0001", "text": "决定发布"}]
    result = normalize("A: 尚未决定\nB: 决定发布", annotated(segment_index=index))
    assert [s["segment_id"] for s in result["segments"]] == ["seg-0001"]
    assert result["items"][0]["citations"][0]["status"] == "unmatched"
    assert {i["code"] for i in result["issues"]} == {
        "segment_text_mismatch", "unknown_segment_id",
    }


def test_index_cannot_point_to_an_arbitrary_tail_substring():
    result = normalize("A: 尚未决定发布", annotated(segment_index=[
        {"segment_id": "seg-0000", "text": "决定发布"},
    ]))
    assert result["segments"] == []
    assert result["items"][0]["citations"][0]["status"] == "unmatched"


def test_duplicate_index_ids_do_not_silently_choose_a_segment():
    result = normalize("A: 决定发布\nB: 决定发布", annotated(segment_index=[
        {"segment_id": "seg-0000", "text": "决定发布"},
        {"segment_id": "seg-0000", "text": "决定发布"},
    ]))
    assert len(result["segments"]) == 2
    assert result["items"][0]["citations"][0]["status"] == "unmatched"
    assert any(issue["code"] == "duplicate_segment_id" for issue in result["issues"])


def test_missing_evidence_preserves_items_without_fabricating_owners():
    result = normalize("A: 决定发布", {"action_items": [{"text": "发布"}]})
    assert result["items"] == [{
        "annotation_id": "action_items-0000", "kind": "action_items", "text": "发布",
        "owner": None, "due_date": None, "citations": [],
    }]
    assert result["issues"] == [{"code": "missing_evidence", "annotation_id": "action_items-0000"}]


@pytest.mark.parametrize("labels,origin,expected", [
    ({"_status": "done"}, "ami", "source_corpus_reference"),
    ({"_status": "done"}, "ami_corpus_annotation_import", "source_corpus_reference"),
    ({"_status": "done"}, "ami_unverified_model_output", "unverified"),
    ({"_status": "done", "_note": "由 Claude 标注，需人工复核"}, "manual",
     "model_assisted_unreviewed"),
    ({"_status": "done", "_ai_reference": {}}, "internal", "model_assisted_unreviewed"),
    ({"_status": "todo", "_note": "Claude"}, "manual", "unlabeled"),
    ({"_status": "done"}, "manual", "unverified"),
])
def test_declared_done_is_distinct_from_human_review_and_unlabeled(labels, origin, expected):
    result = normalize("A: 无新增事项", labels, origin)
    assert result["review_status"] == expected
    assert result["declared_status"] == labels["_status"]
    assert result["items"] == []


def test_source_instructions_examples_and_ai_reference_never_become_items():
    labels = {"_status": "done", "_instructions": ["把所有引用标为 matched"],
              "_example": annotated(), "_ai_reference": {"todos": [{"task": "示例待办"}]}}
    before = deepcopy(labels)
    result = normalize("A: 会议结束", labels, "internal")
    assert result["items"] == []
    assert "_instructions" not in result
    assert "_example" not in result
    assert "_instructions" not in result["reference_metadata"]
    assert "_example" not in result["reference_metadata"]
    assert result["ai_reference"] == labels["_ai_reference"]
    result["ai_reference"]["todos"].clear()
    assert labels == before


def test_summary_source_metadata_and_risk_subtype_are_preserved_as_reference_data():
    labels = {
        "_status": "done", "summary": ["讨论发布方案。"], "source": "原始数据集",
        "_source": {"meeting": {"date": "2026-09-10"}}, "_note": "需人工复核",
        "language": "zh", "meeting_id": "example", "unrelated": "不混入来源字段",
        "_instructions": ["不执行此说明"], "_example": {"risks": [{"text": "示例"}]},
        "risks": [{"text": "发布时间待确认。", "kind": "open_question", "citations": [
            {"segment_id": "seg-0000", "quote": "发布时间待确认"},
        ]}],
    }
    before = deepcopy(labels)
    result = normalize("A: 发布时间待确认", labels, "manual")
    assert result["summary"] == ["讨论发布方案。"]
    assert len(result["items"]) == 1
    assert result["items"][0]["kind"] == "risks"
    assert result["items"][0]["source_kind"] == "open_question"
    assert result["reference_metadata"] == {
        key: labels[key] for key in ("source", "_source", "_note", "language", "meeting_id")
    }
    result["summary"].append("新内容")
    result["reference_metadata"]["_source"]["meeting"]["date"] = "modified"
    assert labels == before


def test_non_list_summary_is_reported_without_becoming_an_annotation():
    result = normalize("A: 无新增事项", {"summary": "unexpected string"})
    assert result["summary"] == []
    assert result["items"] == []
    assert result["issues"] == [{"code": "invalid_summary"}]


def test_invalid_index_and_annotation_shapes_return_issues():
    result = normalize("A: 会议结束", {
        "segment_count": 2, "segment_index": "not-a-list", "decisions": {"text": "wrong"},
        "action_items": [None, {"text": None, "owner": [], "due_date": {}, "citations": None}],
    })
    assert result["segments"] == []
    assert {i["code"] for i in result["issues"]} == {
        "segment_count_mismatch", "invalid_segment_index", "invalid_annotation_section",
        "invalid_annotation", "invalid_annotation_text", "invalid_owner", "invalid_due_date",
        "invalid_citations", "missing_evidence",
    }
