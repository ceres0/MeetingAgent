import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from meeting_agent.schemas import MeetingInput
from meeting_agent.storage import Conflict, NotFound, Store


@pytest.fixture
def meeting():
    return MeetingInput(title="语料会议", transcript="  甲：保留原文。\r\n乙：收到 🦉。  \n")


def test_repeated_import_survives_restart_without_duplicate_chunks(tmp_path, meeting):
    path = tmp_path / "business.sqlite"
    store = Store(path)
    saved, created = store.import_meeting("alpha", "archive:record-1", meeting)
    before = store.get_chunks("alpha", saved["meeting_id"])
    assert created is True
    assert saved["meeting_date"] is None
    store.close()

    reopened = Store(path)
    repeated, created_again = reopened.import_meeting("alpha", "archive:record-1", meeting)
    assert repeated == saved
    assert created_again is False
    assert len(reopened.list_meetings("alpha")) == 1
    assert reopened.get_chunks("alpha", saved["meeting_id"]) == before
    assert "".join(chunk.text for chunk in before) == meeting.transcript
    reopened.close()


@pytest.mark.parametrize("change", [
    {"title": "修改的会议标题"},
    {"meeting_date": "2026-09-10"},
    {"transcript": "甲：修改的原文。"},
])
def test_import_key_binds_all_meeting_fields(tmp_path, meeting, change):
    store = Store(tmp_path / "business.sqlite")
    saved, _ = store.import_meeting("alpha", "source-key", meeting)
    changed = MeetingInput.model_validate(meeting.model_dump(mode="json") | change)
    with pytest.raises(Conflict, match="different meeting"):
        store.import_meeting("alpha", "source-key", changed)
    assert store.get_meeting("alpha", saved["meeting_id"]) == saved
    assert len(store.list_meetings("alpha")) == 1
    assert store.import_meeting("alpha", "source-key", meeting) == (saved, False)
    store.close()


def test_import_source_key_is_scoped_to_workspace(tmp_path, meeting):
    store = Store(tmp_path / "business.sqlite")
    alpha, alpha_created = store.import_meeting("alpha", "same-key", meeting)
    beta_input = MeetingInput(title="另一工作区", transcript="乙：独立的来源内容。")
    beta, beta_created = store.import_meeting("beta", "same-key", beta_input)
    assert alpha_created and beta_created
    assert alpha["meeting_id"] != beta["meeting_id"]
    assert store.import_meeting("alpha", "same-key", meeting) == (alpha, False)
    assert store.import_meeting("beta", "same-key", beta_input) == (beta, False)
    with pytest.raises(NotFound):
        store.get_meeting("beta", alpha["meeting_id"])
    store.close()


def test_different_source_keys_preserve_independent_record_identity(tmp_path, meeting):
    store = Store(tmp_path / "business.sqlite")
    first, first_created = store.import_meeting("alpha", "record-a", meeting)
    second, second_created = store.import_meeting("alpha", "record-b", meeting)
    assert first_created and second_created
    assert first["meeting_id"] != second["meeting_id"]
    store.close()


@pytest.mark.parametrize("failure_stage", ["second_chunk", "source_mapping"])
def test_failed_import_rolls_back_meeting_chunks_and_mapping(tmp_path, meeting, failure_stage):
    path = tmp_path / "business.sqlite"
    store = Store(path)
    existing = store.create_meeting("alpha", meeting)
    with sqlite3.connect(path) as connection:
        existing_chunk_count = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        if failure_stage == "second_chunk":
            connection.execute("""CREATE TRIGGER fail_import BEFORE INSERT ON chunks
                WHEN NEW.ordinal = 1 BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
        else:
            connection.execute("""CREATE TRIGGER fail_import BEFORE INSERT ON external_imports
                BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
    long_input = MeetingInput(title="多分块会议", transcript="甲：本句重复用于构建多分块原文。\n" * 150)
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        store.import_meeting("alpha", "failed-record", long_input)
    assert store.get_meeting("alpha", existing["meeting_id"]) == existing
    assert len(store.list_meetings("alpha")) == 1
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == existing_chunk_count
        assert connection.execute("SELECT COUNT(*) FROM external_imports").fetchone()[0] == 0
        connection.execute("DROP TRIGGER fail_import")
    saved, created = store.import_meeting("alpha", "failed-record", long_input)
    assert created is True
    assert "".join(chunk.text for chunk in store.get_chunks("alpha", saved["meeting_id"])) == long_input.transcript
    assert store.import_meeting("alpha", "failed-record", long_input) == (saved, False)
    store.close()


def test_concurrent_import_creates_one_complete_meeting(tmp_path, meeting):
    store = Store(tmp_path / "business.sqlite")
    barrier = Barrier(8)

    def submit(_):
        barrier.wait()
        return store.import_meeting("alpha", "concurrent-source", meeting)

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(submit, range(8)))
    assert sum(created for _, created in results) == 1
    identifiers = {saved["meeting_id"] for saved, _ in results}
    assert len(identifiers) == 1
    assert len(store.list_meetings("alpha")) == 1
    assert "".join(chunk.text for chunk in store.get_chunks("alpha", identifiers.pop())) == meeting.transcript
    store.close()
