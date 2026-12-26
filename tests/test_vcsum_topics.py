"""VCSum source-topic alignment without summary/headline input features."""

import json

import pytest

from meeting_agent.schemas import MeetingInput
from meeting_agent.vcsum_topics import align_vcsum_topics


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8")


def _fixture(tmp_path, *, context=None, speakers=None, ends=None):
    raw = tmp_path / "raw"
    context = [["能源", "方案。"], ["价格两元。"], ["确认。"]] if context is None else context
    speakers = [1, 1, 2] if speakers is None else speakers
    ends = [0, 2] if ends is None else ends
    context_row = {"id": "7", "av_num": 12345, "context": context,
                   "speaker": speakers, "eos_index": ends}
    annotation = {"id": "7", "av_num": 12345, "eos_index": ends,
                  "summary": "THIS TEXT MUST NEVER BECOME RETRIEVAL INPUT"}
    _write(raw / "vcsum_data/overall_context.txt", [context_row])
    _write(raw / "vcsum_data/long_train.txt", [annotation])
    _write(raw / "vcsum_data/long_dev.txt", [])
    _write(raw / "vcsum_data/long_test.txt", [])
    transcript = ""
    for speaker, sentences in zip(speakers, context, strict=False):
        text = "".join(sentences).strip() if isinstance(sentences, list) else sentences
        if text:
            transcript += f"发言人{speaker}: {text}\n"
    return raw, transcript


def _record(path):
    return json.loads(path.read_text().splitlines()[0])


def test_exact_source_endpoints_and_speakers_are_preserved(tmp_path):
    raw, transcript = _fixture(tmp_path)
    segments, audit = align_vcsum_topics(raw, "12345", transcript)
    assert audit["confidence"] == "exact"
    assert audit["alignment_method"] == "exact-source-render"
    assert audit["unaligned_transcript_chars"] == 0
    assert audit["total_source_utterances"] == 3
    assert audit["aligned_source_utterances"] == 3
    assert audit["eos_index_convention"] == "zero-based inclusive utterance ends"
    assert audit["source_row_id"] == "7"
    assert audit["annotation_split"] == "train"
    assert audit["eos_index"] == [0, 2]
    assert [segment.topic for segment in segments] == [
        "vcsum.12345.topic.1", "vcsum.12345.topic.2", "vcsum.12345.topic.2"]
    assert [segment.speaker for segment in segments] == ["发言人1", "发言人1", "发言人2"]
    assert all(segment.timestamp_start is None and segment.timestamp_end is None
               for segment in segments)
    assert audit["reference_boundaries"][0]["char_offset"] == len("发言人1: 能源方案。\n")
    assert audit["reference_regions"][1]["utterance_start"] == 1
    assert audit["reference_regions"][1]["utterance_end"] == 2
    for trace, expected in zip(audit["utterance_alignments"], ["能源方案。", "价格两元。", "确认。"], strict=True):
        assert transcript[trace["content_char_start"]:trace["content_char_end"]] == expected
    assert "summary" not in str(audit["source_fields_used"])
    assert "THIS TEXT" not in str(audit)
    MeetingInput(title="source", transcript=transcript, segments=segments)


def test_empty_utterances_keep_original_eos_indices(tmp_path):
    raw, transcript = _fixture(tmp_path, context=[["一。"], [], ["二。"], ["三。"]],
                               speakers=[1, 1, 2, 1], ends=[0, 3])
    segments, audit = align_vcsum_topics(raw, "12345", transcript)
    assert len(segments) == 3
    assert audit["total_source_utterances"] == 4
    assert audit["empty_source_utterances"] == 1
    assert audit["utterance_alignments"][1]["char_start"] is None
    assert audit["utterance_alignments"][2]["utterance_index"] == 2
    assert audit["reference_regions"][1]["utterance_start"] == 1
    assert segments[1].topic == "vcsum.12345.topic.2"


def test_empty_topic_region_cannot_receive_invented_coordinates(tmp_path):
    raw, transcript = _fixture(tmp_path, context=[[], ["内容。"]], speakers=[1, 2], ends=[0, 1])
    with pytest.raises(ValueError, match="no renderable utterances"):
        align_vcsum_topics(raw, "12345", transcript)


def test_scalar_and_list_whitespace_follow_original_renderer(tmp_path):
    raw, transcript = _fixture(tmp_path, context=[["  一。 "], "  二。 "], speakers=[1, 2], ends=[1])
    segments, audit = align_vcsum_topics(raw, "12345", transcript)
    assert transcript == "发言人1: 一。\n发言人2:   二。 \n"
    assert len(segments) == 2
    assert audit["total_source_content_chars"] == len("一。") + len("  二。 ")


@pytest.mark.parametrize("change", ["changed_word", "missing_line", "extra_line", "crlf", "missing_newline"])
def test_transcript_changes_return_no_source_annotations(tmp_path, change):
    raw, transcript = _fixture(tmp_path)
    if change == "changed_word":
        transcript = transcript.replace("两元", "三元")
    elif change == "missing_line":
        transcript = "\n".join(transcript.splitlines()[1:]) + "\n"
    elif change == "extra_line":
        transcript += transcript.splitlines()[0] + "\n"
    elif change == "crlf":
        transcript = transcript.replace("\n", "\r\n")
    else:
        transcript = transcript.rstrip("\n")
    segments, audit = align_vcsum_topics(raw, "12345", transcript)
    assert segments == []
    assert audit["confidence"] == "none"
    assert audit["matched_source_content_chars"] == 0
    assert audit["reference_regions"] == []
    assert audit["reference_boundaries"] == []
    assert audit["utterance_alignments"] == []
    assert not audit["exact_source_coordinate_verification"]


@pytest.mark.parametrize("ends", [[0, 0, 2], [-1, 2], [0, 1], [1, 3], [True, 2], [], [0, 2.0]])
def test_invalid_or_one_based_eos_is_not_silently_corrected(tmp_path, ends):
    raw, transcript = _fixture(tmp_path, ends=ends)
    with pytest.raises(ValueError, match="eos_index"):
        align_vcsum_topics(raw, "12345", transcript)


@pytest.mark.parametrize("change", ["eos", "row_id", "duplicate_split", "duplicate_context", "row_collision"])
def test_copies_must_identify_the_same_single_source_row(tmp_path, change):
    raw, transcript = _fixture(tmp_path)
    path = raw / "vcsum_data/long_train.txt"
    row = _record(path)
    if change == "eos":
        row["eos_index"] = [1, 2]
        _write(path, [row])
    elif change == "row_id":
        row["id"] = "8"
        _write(path, [row])
    elif change == "duplicate_split":
        _write(raw / "vcsum_data/long_dev.txt", [row])
    elif change == "duplicate_context":
        path = raw / "vcsum_data/overall_context.txt"
        row = _record(path)
        _write(path, [row, row])
    else:
        other = {**row, "av_num": 54321}
        _write(path, [row, other])
    with pytest.raises(ValueError):
        align_vcsum_topics(raw, "12345", transcript)


def test_mismatched_speaker_count_does_not_truncate_source(tmp_path):
    raw, transcript = _fixture(tmp_path, speakers=[1, 1])
    with pytest.raises(ValueError, match="equal nonzero length"):
        align_vcsum_topics(raw, "12345", transcript)


def test_summary_agenda_and_highlights_cannot_become_topic_labels(tmp_path):
    raw, transcript = _fixture(tmp_path)
    segments, first = align_vcsum_topics(raw, "12345", transcript)
    path = raw / "vcsum_data/long_train.txt"
    row = _record(path)
    row.update(summary="secret changed answer", agenda=["secret topic"], discussion=["secret fact"])
    _write(path, [row])
    (raw / "vcsum_data/overall_highlights.txt").write_text("unread invalid data")
    again, second = align_vcsum_topics(raw, "12345", transcript)
    assert again == segments
    assert first["reference_regions"] == second["reference_regions"]
    assert first["raw_source_sha256"] != second["raw_source_sha256"]  # physical file integrity
    assert "secret" not in str(second)
    assert not any("highlight" in path for path in second["source_files_sha256"])


def test_raw_path_and_numeric_source_scope_are_enforced(tmp_path):
    raw, transcript = _fixture(tmp_path)
    with pytest.raises(ValueError, match="raw numeric"):
        align_vcsum_topics(raw, "../12345", transcript)
    with pytest.raises(ValueError, match="raw numeric"):
        align_vcsum_topics(raw, "vcsum-12345", transcript)
    path = raw / "vcsum_data/long_train.txt"
    outside = tmp_path / "outside.txt"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="leaves raw root"):
        align_vcsum_topics(raw, "12345", transcript)


def test_duplicate_json_keys_are_rejected(tmp_path):
    raw, transcript = _fixture(tmp_path)
    path = raw / "vcsum_data/long_train.txt"
    path.write_text('{"id":"7","av_num":12345,"eos_index":[0,2],"eos_index":[1,2]}\n')
    with pytest.raises(ValueError, match="duplicate VCSum source JSON key"):
        align_vcsum_topics(raw, "12345", transcript)


def test_missing_partition_does_not_hide_possible_duplicate_source(tmp_path):
    raw, transcript = _fixture(tmp_path)
    (raw / "vcsum_data/long_test.txt").unlink()
    with pytest.raises(FileNotFoundError):
        align_vcsum_topics(raw, "12345", transcript)
