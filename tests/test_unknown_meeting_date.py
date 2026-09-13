import sqlite3

import pytest

from meeting_agent.schemas import MeetingInput
from meeting_agent.storage import Store


@pytest.mark.parametrize("date_fields", [{}, {"meeting_date": None}])
def test_missing_and_null_meeting_date_are_unknown(date_fields):
    meeting = MeetingInput.model_validate({
        "title": "未标注日期的会议", "transcript": "发言人：讨论接口。", **date_fields,
    })
    assert meeting.meeting_date is None
    assert meeting.model_dump(mode="json")["meeting_date"] is None


def test_unknown_date_roundtrips_in_existing_not_null_database(tmp_path):
    database = tmp_path / "legacy.sqlite"
    original = "  张三：保留已有会议。\r\n李四：确认。  "
    # This is the original schema, created before Store sees the database.
    with sqlite3.connect(database) as connection:
        connection.execute("""
            CREATE TABLE meetings (
                meeting_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
                title TEXT NOT NULL, meeting_date TEXT NOT NULL, transcript TEXT NOT NULL,
                created_at TEXT NOT NULL, UNIQUE(workspace_id, meeting_id)
            )
        """)
        connection.execute(
            "INSERT INTO meetings VALUES (?, ?, ?, ?, ?, ?)",
            ("legacy-meeting", "local", "历史会议", "2026-09-09", original, "2026-09-09T00:00:00Z"),
        )

    transcript = "  发言人甲：来源未提供会议日期。\r\n\n发言人乙：保留 emoji 🦉。  \n"
    store = Store(database)
    created = store.create_meeting("local", MeetingInput(title="未知日期会议", transcript=transcript))
    assert created["meeting_date"] is None
    assert created["transcript"] == transcript
    assert store.get_meeting("local", created["meeting_id"])["meeting_date"] is None
    assert store.get_meeting("local", "legacy-meeting")["meeting_date"] == "2026-09-09"
    assert store.get_meeting("local", "legacy-meeting")["transcript"] == original
    listed = {meeting["meeting_id"]: meeting for meeting in store.list_meetings("local")}
    assert listed[created["meeting_id"]]["meeting_date"] is None
    assert listed["legacy-meeting"]["meeting_date"] == "2026-09-09"
    chunks = store.get_chunks("local", created["meeting_id"])
    assert "".join(chunk.text for chunk in chunks) == transcript
    for chunk in chunks:
        assert transcript[chunk.char_start:chunk.char_end] == chunk.text
    store.close()

    with sqlite3.connect(database) as connection:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(meetings)")}
        assert columns["meeting_date"][3] == 1  # The legacy NOT NULL constraint remains.
        persisted = dict(connection.execute("SELECT meeting_id, meeting_date FROM meetings"))
        assert persisted[created["meeting_id"]] == ""
        assert persisted["legacy-meeting"] == "2026-09-09"

    reopened = Store(database)
    assert reopened.get_meeting("local", created["meeting_id"])["meeting_date"] is None
    assert reopened.get_meeting("local", created["meeting_id"])["transcript"] == transcript
    reopened.close()


def test_known_date_preserves_existing_iso_result(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    meeting = MeetingInput(
        title="已知日期会议", meeting_date="2026-09-10", transcript="发言人：日期明确。",
    )
    created = store.create_meeting("local", meeting)
    assert created["meeting_date"] == "2026-09-10"
    assert store.get_meeting("local", created["meeting_id"])["meeting_date"] == "2026-09-10"
    assert store.list_meetings("local")[0]["meeting_date"] == "2026-09-10"
    store.close()
