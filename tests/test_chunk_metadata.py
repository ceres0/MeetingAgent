import hashlib
import json
import sqlite3

import pytest
from pydantic import ValidationError

from meeting_agent.schemas import MeetingInput, RetrievalFilters, RunRequest, TranscriptSegment
from meeting_agent.storage import Conflict, NotFound, Store


def _hash(payload):
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def _annotated_meeting():
    first = "甲：" + "产品发布范围已经确认。" * 110 + "\r\n"
    second = "乙：招聘预算下周提交。\n"
    return MeetingInput(title="有来源元数据", transcript=first + second, segments=[
        TranscriptSegment(char_start=0, char_end=len(first), speaker="甲",
                          timestamp_start=0, timestamp_end=75.5, topic="发布"),
        TranscriptSegment(char_start=len(first), char_end=len(first + second), speaker="乙",
                          timestamp_start=80, timestamp_end=84, topic="招聘"),
    ])


@pytest.mark.parametrize("annotation", [
    {"char_start": -1, "char_end": 2},
    {"char_start": 1, "char_end": 1},
    {"char_start": 2, "char_end": 1},
    {"char_start": 0, "char_end": 1, "timestamp_start": -1},
    {"char_start": 0, "char_end": 1, "timestamp_start": float("nan")},
    {"char_start": 0, "char_end": 1, "timestamp_end": float("inf")},
    {"char_start": 0, "char_end": 1, "timestamp_start": 4, "timestamp_end": 3},
    {"char_start": 0, "char_end": 1, "speaker": " "},
    {"char_start": 0, "char_end": 1, "topic": ""},
])
def test_invalid_source_annotations_are_rejected(annotation):
    with pytest.raises(ValidationError):
        TranscriptSegment.model_validate(annotation)


@pytest.mark.parametrize("segments", [
    [{"char_start": 0, "char_end": 4}],
    [{"char_start": 0, "char_end": 2}, {"char_start": 1, "char_end": 3}],
    [{"char_start": 2, "char_end": 3}, {"char_start": 0, "char_end": 1}],
])
def test_meeting_rejects_out_of_bounds_overlapping_or_unordered_segments(segments):
    with pytest.raises(ValidationError):
        MeetingInput(title="test", transcript="甲乙丙", segments=segments)


@pytest.mark.parametrize("filters", [
    {"timestamp_start": -1}, {"timestamp_end": float("nan")},
    {"timestamp_start": float("inf")}, {"timestamp_start": 5, "timestamp_end": 4},
    {"speaker": " "}, {"topic": ""},
])
def test_invalid_retrieval_filters_are_rejected(filters):
    with pytest.raises(ValidationError):
        RetrievalFilters.model_validate(filters)


def test_metadata_roundtrip_clips_char_ranges_and_preserves_recorded_timestamps(tmp_path):
    path = tmp_path / "business.sqlite"
    original = _annotated_meeting()
    store = Store(path)
    saved = store.create_meeting("alpha", original)
    store.close()
    reopened = Store(path)
    assert reopened.get_meeting("alpha", saved["meeting_id"]) == saved
    assert saved["segments"] == [segment.model_dump(mode="json") for segment in original.segments]
    chunks = reopened.get_chunks("alpha", saved["meeting_id"])
    assert len(chunks) >= 2
    assert "".join(chunk.text for chunk in chunks) == original.transcript
    for chunk in chunks:
        assert original.transcript[chunk.char_start:chunk.char_end] == chunk.text
        assert chunk.parent_id is None
        for segment in chunk.segments:
            assert chunk.char_start <= segment.char_start < segment.char_end <= chunk.char_end
            source = next(item for item in original.segments if item.speaker == segment.speaker)
            assert segment.timestamp_start == source.timestamp_start
            assert segment.timestamp_end == source.timestamp_end
            assert segment.topic == source.topic
    assert chunks[0].speaker == "甲"
    assert chunks[0].speakers == ["甲"]
    assert chunks[0].topic == "发布"
    assert chunks[-1].speakers == ["甲", "乙"]
    assert chunks[-1].speaker is None
    assert chunks[-1].topic is None
    assert chunks[-1].timestamp_end == 84
    reopened.close()


def test_metadata_access_and_foreign_keys_are_scoped(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    saved = store.create_meeting("alpha", _annotated_meeting())
    for getter in (store.get_meeting, store.get_chunks):
        with pytest.raises(NotFound):
            getter("beta", saved["meeting_id"])
    with store._connection(write=True) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO meeting_metadata VALUES (?,?,?)",
                           ("beta", saved["meeting_id"], "[]"))
    store.close()


def test_additive_migration_preserves_existing_chunks_and_import_and_run_hashes(tmp_path):
    path = tmp_path / "business.sqlite"
    meeting = MeetingInput(title="旧版本会议", transcript="甲：历史引用内容。\n乙：收到。")
    old = Store(path)
    saved, _ = old.import_meeting("alpha", "legacy-source", meeting)
    request = RunRequest(meeting_id=saved["meeting_id"], question="历史问题", idempotency_key="old")
    run, _ = old.create_run("alpha", request)
    before_chunks = old.get_chunks("alpha", saved["meeting_id"])
    old.close()
    with sqlite3.connect(path) as connection:
        columns_before = connection.execute("PRAGMA table_info(chunks)").fetchall()
        connection.execute("DROP TABLE meeting_metadata")
        connection.execute("DROP TABLE run_metadata")
        # Seed hashes in exactly the payload shape used before metadata existed.
        connection.execute("UPDATE external_imports SET input_hash=?", (_hash({
            "title": meeting.title, "meeting_date": None, "transcript": meeting.transcript,
        }),))
        connection.execute("UPDATE runs SET input_hash=?", (_hash({
            "meeting_id": saved["meeting_id"], "question": request.question, "mode": "qa",
        }),))
    migrated = Store(path)
    assert migrated.import_meeting("alpha", "legacy-source", meeting) == (saved, False)
    assert migrated.create_run("alpha", request) == (run, False)
    assert migrated.get_chunks("alpha", saved["meeting_id"]) == before_chunks
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA table_info(chunks)").fetchall() == columns_before
        assert connection.execute("SELECT COUNT(*) FROM meeting_metadata").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM run_metadata").fetchone()[0] == 0
    migrated.close()


def test_import_hash_includes_nonempty_annotations(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    meeting = _annotated_meeting()
    saved, created = store.import_meeting("alpha", "annotated-source", meeting)
    assert created
    assert store.import_meeting("alpha", "annotated-source", meeting) == (saved, False)
    changes = meeting.model_dump(mode="json")
    changes["segments"][0]["topic"] = "不同议题"
    with pytest.raises(Conflict):
        store.import_meeting("alpha", "annotated-source", MeetingInput.model_validate(changes))
    with pytest.raises(Conflict):
        store.import_meeting("alpha", "annotated-source", meeting.model_copy(update={"segments": []}))
    assert len(store.list_meetings("alpha")) == 1
    store.close()


@pytest.mark.parametrize("stage", ["meeting_metadata", "external_imports"])
def test_metadata_and_source_mapping_commit_atomically(tmp_path, stage):
    path = tmp_path / "business.sqlite"
    store = Store(path)
    with sqlite3.connect(path) as connection:
        connection.execute(f"""CREATE TRIGGER fail_metadata BEFORE INSERT ON {stage}
            BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        store.import_meeting("alpha", "source", _annotated_meeting())
    with sqlite3.connect(path) as connection:
        for table in ("meetings", "chunks", "meeting_metadata", "external_imports"):
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    store.close()


def test_run_filters_are_durable_scoped_and_part_of_idempotency(tmp_path):
    path = tmp_path / "business.sqlite"
    store = Store(path)
    saved = store.create_meeting("alpha", _annotated_meeting())
    filters = RetrievalFilters(speaker="甲", topic="发布", timestamp_start=0, timestamp_end=60)
    request = RunRequest(meeting_id=saved["meeting_id"], question="谁负责发布？",
                         retrieval_filters=filters, idempotency_key="filtered")
    run, created = store.create_run("alpha", request)
    assert created
    assert run["retrieval_filters"] == filters.model_dump(mode="json")
    store.close()
    reopened = Store(path)
    assert reopened.get_run("alpha", run["run_id"]) == run
    assert reopened.create_run("alpha", request) == (run, False)
    updated = reopened.update_run("alpha", run["run_id"], status="running")
    assert updated["retrieval_filters"] == run["retrieval_filters"]
    with pytest.raises(Conflict):
        reopened.create_run("alpha", request.model_copy(update={"retrieval_filters": None}))
    with pytest.raises(NotFound):
        reopened.get_run("beta", run["run_id"])
    with reopened._connection(write=True) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO run_metadata VALUES (?,?,?)", ("beta", run["run_id"], "{}"))
    reopened.close()


def test_failed_run_metadata_insert_rolls_back_run(tmp_path):
    path = tmp_path / "business.sqlite"
    store = Store(path)
    saved = store.create_meeting("alpha", _annotated_meeting())
    with sqlite3.connect(path) as connection:
        connection.execute("""CREATE TRIGGER fail_run_metadata BEFORE INSERT ON run_metadata
            BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        store.create_run("alpha", RunRequest(meeting_id=saved["meeting_id"], question="发布？",
                                             retrieval_filters=RetrievalFilters(speaker="甲")))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM run_metadata").fetchone()[0] == 0
    store.close()
