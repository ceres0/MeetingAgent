"""Contract regression only. Real source documents remain outside the repository."""

import json

import pytest
from pydantic import ValidationError

from meeting_agent.schemas import MeetingInput
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document


def parse(value):
    packet = Intake(parts=[{"format": "json", "content": json.dumps(value, ensure_ascii=False)}])
    m, parts = normalize(packet)
    return m, parts, document(m.model_dump(mode="json"), parts, [])


def test_annotation_sidecars_never_enter_meeting():
    raw = {
        "meeting_transcripts": [
            {"speaker": "A", "content": "🙂 谢谢。"},
            {"speaker": "B", "content": "  "},
            {"speaker": "C", "content": "下一条。"},
        ],
        "topic_list": [{"topic": "SIDE_TOPIC"}],
        "specific_query_list": [{"answer": "SIDE_ANSWER"}],
        "general_query_list": [{"query": "SIDE_QUESTION"}],
    }
    m, parts, doc = parse(raw)
    assert "SIDE_" not in str(doc) and "SIDE_" not in str(m)
    assert parts[0]["skipped_blank"] == 1 and parts[0]["blank_rows"] == [2]
    assert [t["speaker"] for t in doc["turns"]] == ["A", "C"]
    assert m.transcript == "🙂 谢谢。\n下一条。"
    assert all(t["quote"] == m.transcript[t["char_start"] : t["char_end"]] for t in doc["turns"])
    with pytest.raises(SourceError):
        parse({**raw, "transcript": "two possible sources"})


def test_minutes_record_is_not_transcript():
    row = {
        "id": 5,
        "uid": "a",
        "transcript": "The meeting is in session.",
        "summary": "NEVER-IMPORT",
    }
    m, _, doc = parse(row)
    assert m.transcript == row["transcript"] and "NEVER-IMPORT" not in str(doc)
    with pytest.raises(SourceError):
        parse({"transcript": "ok", "summary": "should not silently ignore unknown data"})


def test_timed_segments_need_matching_full_text_and_keep_stamps():
    raw = {
        "text": "First. Second.",
        "segments": [
            {"start": 0, "end": 1.2, "text": "First."},
            {"start": 2, "end": 3, "text": " Second.", "speaker": "R."},
        ],
    }
    _, parts, doc = parse(raw)
    assert parts[0]["source_format"] == "timed_segments"
    assert [t["start"] for t in doc["turns"]] == [0, 2]
    with pytest.raises(SourceError, match="segment_text_mismatch"):
        parse({**raw, "text": "First. Second. Third."})


def test_blank_rows_do_not_let_invalid_or_missing_metadata_pass():
    with pytest.raises(SourceError, match="no_speech"):
        parse({"turns": [{"text": " "}]})
    with pytest.raises(SourceError):
        parse({"turns": [{"text": " ", "timestamp_start": -1}, {"text": "valid"}]})
    with pytest.raises(SourceError):
        parse({"turns": [{"text": "before"}, {"text": None}, {"text": "after"}]})


def test_long_studio_path_preserves_tail_without_changing_legacy_contract(client):
    text = "The next motion. " * 19100 + "Concluding remarks."
    with pytest.raises(ValidationError):
        MeetingInput(title="Legacy", transcript=text)
    root = "/v1/studio"
    data = {"parts": [{"content": text}]}
    preview = client.post(root + "/imports/preview", json=data)
    assert preview.status_code == 200
    mid = client.post(
        root + "/imports",
        json={**data, "preview_hash": preview.json()["preview_hash"], "idempotency_key": "long"},
    ).json()["meeting_id"]
    detail = client.get(root + "/meetings/" + mid).json()
    assert detail["turns"][-1]["quote"].endswith("Concluding remarks.")
    assert detail["turns"][-1]["char_end"] == len(text)
    assert client.get("/v1/meetings/" + mid).json()["transcript"] == text
    with pytest.raises(SourceError):
        normalize(Intake(parts=[{"content": "a" * 500001}]))


def test_chat_clock_is_not_a_media_timestamp():
    raw = "19:05:12 <dev-1> Great question.\n19:05:17 <pm> We'll review."
    m, p = normalize(Intake(parts=[{"content": raw}]))
    doc = document(m.model_dump(mode="json"), p, [])
    turn = doc["turns"][0]
    assert turn["clock"] == "19:05:12" and turn["speaker"] == "dev-1"
    assert turn["start"] is None and turn["text"] == "Great question."


def test_parallel_sentence_and_speaker_vectors_preserve_original_words_without_sidecars():
    raw = {
        "context": [["我来", "整理小票。"], [" "], "第二句。"],
        "speaker": [1, 2, "甲"],
        "eos_index": [1, 2],
        "highlights": [1, 2],
        "discussion": "SIDE_GOLD",
        "agenda": "SIDE_AGENDA",
    }
    meeting, parts, d = parse(raw)
    assert meeting.transcript == "我来整理小票。\n第二句。"
    assert parts[0]["source_format"] == "speaker_vector" and parts[0]["blank_rows"] == [2]
    assert [t["speaker"] for t in d["turns"]] == ["发言人1", "甲"]
    assert not any(t.get("topic") for t in d["turns"])
    assert "SIDE_" not in str(d)
    for change in [
        {"speaker": [1, 2]},
        {"speaker": [True, 2, 3]},
        {"context": [["ok"], [4], ["no"]]},
        {"turns": [{"text": "ambiguous"}]},
        {"transcript": "two sources"},
    ]:
        with pytest.raises(SourceError):
            parse({**raw, **change})
