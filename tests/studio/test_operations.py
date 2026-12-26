import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from meeting_agent.cli import app
from meeting_agent.storage import Store
from meeting_agent.studio.operations import DATABASES, intake_files, snapshot, submit

SAMPLES = Path(__file__).resolve().parents[2] / "data/examples"


def test_both_sample_connectors_and_replayed_external_events(client):
    packet = intake_files(
        [SAMPLES / "studio-sample.json"], provider="simulation", external_id="weekly"
    )
    preview = submit(client, packet, False)
    assert preview["timed"] == 3 and preview["speaker_count"] == 3
    assert not client.get("/v1/studio/library").json()["meetings"]
    saved = submit(client, packet, True)
    assert saved["created"]
    assert not submit(client, packet, True)["created"]
    other = intake_files(
        [SAMPLES / "studio-followup.vtt"], provider="simulation", external_id="weekly"
    )
    with pytest.raises(ValueError, match="HTTP_409"):
        submit(client, other, True)
    revised = intake_files(
        [SAMPLES / "studio-followup.vtt"], provider="simulation", external_id="weekly", revision="2"
    )
    assert submit(client, revised, True)["created"]
    assert not client.get("/v1/product/tasks").json()


def test_backup_and_recovery_exclude_credentials_and_keep_history(client, tmp_path):
    packet = intake_files([SAMPLES / "studio-sample.json"])
    mid = submit(client, packet, True)["meeting_id"]
    path = "/v1/studio/meetings/" + mid
    current = client.get(path).json()
    edit = {
        "kind": "memo",
        "target": "meeting",
        "value": "已校验",
        "base_revision": 0,
        "source_revision": current["source_revision"],
        "idempotency_key": "one",
    }
    assert client.post(path + "/corrections", json=edit).status_code == 200
    (tmp_path / ".env").write_text("DO_NOT_COPY")
    backup = tmp_path / "snapshot"
    assert snapshot(tmp_path, backup)["status"] == "backed_up"
    assert {p.name for p in backup.iterdir()} == {*DATABASES, "meeting-studio-backup.json"}
    assert not (backup / ".env").exists()
    restored = tmp_path / "restore"
    assert snapshot(backup, restored, restore=True)["status"] == "restored"
    with pytest.raises(FileExistsError):
        snapshot(backup, restored, restore=True)
    store = Store(restored / "business.db")
    try:
        assert store.get_meeting("a", mid)["title"] == current["title"]
        with store._connection() as db:
            assert db.execute("SELECT value FROM studio_edits").fetchone()[0] == "已校验"
    finally:
        store.close()
    (backup / "business.db").write_bytes(b"modified")
    with pytest.raises(ValueError, match="digest_mismatch"):
        snapshot(backup, tmp_path / "bad", restore=True)
    assert not (tmp_path / "bad").exists()


def test_snapshot_refuses_active_jobs_and_symlinks(client, tmp_path):
    with client.app.state.store._connection(write=True) as db:
        db.execute(
            "INSERT INTO studio_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "test",
                "a",
                "sample",
                "x",
                0,
                "demo",
                "h",
                "ask",
                "fake",
                "running",
                1,
                1,
                None,
                None,
                "a",
                "b",
            ),
        )
    with pytest.raises(ValueError, match="pending_job"):
        snapshot(tmp_path, tmp_path / "backup")
    linked = tmp_path / "linked"
    linked.mkdir()
    for f in DATABASES:
        (linked / f).symlink_to(tmp_path / f)
    with pytest.raises(ValueError, match="missing_database"):
        snapshot(linked, tmp_path / "reject")


def test_backup_cli_accepts_relative_new_paths_and_rejects_overwrite(client, tmp_path):
    runner = CliRunner()
    result = runner.invoke(app, ["studio-backup", "saved", "--data-dir", "."])
    assert result.exit_code == 0, result.output
    replay = runner.invoke(app, ["studio-backup", "saved", "--data-dir", "."])
    assert replay.exit_code == 2 and json.loads(replay.stdout)["error"] == "destination_exists"
    restore = runner.invoke(app, ["studio-restore", "saved", "verified"])
    assert restore.exit_code == 0, restore.output
    with sqlite3.connect(tmp_path / "verified/business.db") as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
