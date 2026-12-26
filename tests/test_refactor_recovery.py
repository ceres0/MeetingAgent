"""L3 acceptance: separate interpreters, real SQLite and actual LangGraph replay.

The child can delay checkpoint writes or inject post-commit process exits.
No endpoint, storage return value, transaction, or checkpoint is mocked.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from meeting_agent.storage import Store

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "scripts/refactor_recovery_probe.py"
LEGACY = ROOT / "tests/fixtures/refactor_legacy"
CRASH_EXIT = 73


def probe(directory, operation, *options, expected=0):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT / "src")}
    completed = subprocess.run(
        [sys.executable, str(PROBE), operation, str(directory), *options],
        cwd=directory.parent, env=env, text=True, capture_output=True, timeout=40,
    )
    accepted = {expected} if isinstance(expected, int) else expected
    assert completed.returncode in accepted, completed.stdout + completed.stderr
    if expected == CRASH_EXIT:
        result = json.loads((directory / "crash.json").read_text())
    else:
        result = json.loads(completed.stdout.splitlines()[-1])
    report = os.environ.get("REFACTOR_RECOVERY_REPORT_DIR")
    if report:
        target = Path(report)
        target.mkdir(parents=True, exist_ok=True)
        key = f"{directory.name}-{operation}-{result['pid']}.json"
        (target / key).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def task_ids(result):
    return {task["task_id"] for task in result["tasks"]}


def assert_event_integrity(result):
    events = result["events"]
    assert events and len({event["id"] for event in events}) == len(events)
    assert [event["id"] for event in events] == sorted(event["id"] for event in events)
    assert {event["run_id"] for event in events} == {result["run"]["run_id"]}
    assert {event["workspace_id"] for event in events} == {"local"}


def completed_task(result, *, owner="小王"):
    assert result["run"]["status"] == "completed", result["run"]
    assert result["proposal"]["status"] == "executed"
    assert len(result["tasks"]) == result["table_counts"]["tasks"] == 1
    task = result["tasks"][0]
    assert task["owner"] == owner
    assert task["title"] == "提交测试报告"
    assert task["proposal_hash"] == result["proposal"]["proposal_hash"]
    assert task["run_id"] == result["run"]["run_id"]
    assert_event_integrity(result)
    return task


def restore_legacy(directory, *, approved=False, failed=False):
    directory.mkdir()
    for name in ("business", "checkpoints"):
        fixture = LEGACY / (f"failed_{name}.sql" if failed else
                            "approved_business.sql" if name == "business" and approved
                            else f"waiting_{name}.sql")
        manifest = json.loads((LEGACY / "manifest.json").read_text())
        assert hashlib.sha256(fixture.read_bytes()).hexdigest() == manifest["files"][fixture.name]
        with sqlite3.connect(directory / f"{name}.sqlite") as connection:
            connection.executescript(fixture.read_text())


def test_proposal_commit_hard_exit_reuses_same_proposal(tmp_path):
    """AT-039 L3: proposal commit before checkpoint; no regeneration or duplicate version."""
    directory = tmp_path / "proposal-crash"
    crashed = probe(directory, "start", "--crash-after", "save_proposal", expected=CRASH_EXIT)
    assert crashed["boundary"] in {"save_proposal", "save_versioned_proposal"}
    before = probe(directory, "inspect")
    assert before["checkpoint_next"] == ["proposal"]
    assert before["tasks"] == []
    recovered = probe(directory, "retry")
    assert recovered["pid"] != crashed["pid"] != before["pid"]
    assert recovered["run"]["status"] == "awaiting_approval"
    assert recovered["proposal"]["proposal_hash"] == crashed["committed_result"]["proposal_hash"]
    assert recovered["proposal"]["actions"] == crashed["committed_result"]["actions"]
    assert recovered["table_counts"]["proposal_revisions"] == 1
    assert recovered["table_counts"]["proposals"] == 1
    assert recovered["table_counts"]["tasks"] == 0
    published = [event for event in recovered["events"] if event["event"] == "proposal_version_published"]
    assert len(published) == 1
    assert published[0]["data"]["proposal_hash"] == recovered["proposal"]["proposal_hash"]
    # Draft output survives in the actual old node checkpoint; no new model call.
    assert [event for event in before["events"] if event["event"] == "model.usage"] == [
        event for event in recovered["events"] if event["event"] == "model.usage"
    ]
    assert_event_integrity(recovered)


def test_approval_commit_hard_exit_before_resume_executes_once(tmp_path):
    """AT-040 L3: persisted exact approval survives a new interpreter and remains scoped."""
    directory = tmp_path / "approval-crash"
    waiting = probe(directory, "start")
    assert waiting["run"]["status"] == "awaiting_approval"
    crashed = probe(directory, "approve", "--crash-after", "decide_proposal", expected=CRASH_EXIT)
    before = probe(directory, "inspect")
    assert before["proposal"]["status"] == "approved"
    assert before["checkpoint_next"] == ["approval"]
    assert before["tasks"] == []
    approvals = [event for event in before["events"] if event["event"] == "proposal_approved"]
    assert len(approvals) == 1
    assert approvals[0]["data"]["actor_id"] == "local"
    assert approvals[0]["data"]["proposal_hash"] == waiting["proposal"]["proposal_hash"]
    recovered = probe(directory, "retry")
    completed_task(recovered)
    assert recovered["pid"] != crashed["pid"]
    assert recovered["proposal"]["proposal_hash"] == waiting["proposal"]["proposal_hash"]
    repeated = probe(directory, "approve")
    assert task_ids(repeated) == task_ids(recovered)
    assert repeated["table_counts"]["tasks"] == 1


def test_task_commit_hard_exit_replays_existing_task_ids(tmp_path):
    """AT-041 AT-026 L3: transaction commit then process death cannot duplicate tasks."""
    directory = tmp_path / "execution-crash"
    probe(directory, "start")
    crashed = probe(directory, "approve", "--crash-after", "execute_proposal", expected=CRASH_EXIT)
    before = probe(directory, "inspect")
    assert before["checkpoint_next"] == ["execute"]
    assert before["proposal"]["status"] == "executed"
    committed_ids = {task["task_id"] for task in crashed["committed_result"]}
    assert committed_ids == task_ids(before) and len(committed_ids) == 1
    committed_events = [event for event in before["events"] if event["event"] == "proposal_execution_committed"]
    assert len(committed_events) == 1
    assert set(committed_events[0]["data"]["task_ids"]) == committed_ids
    assert committed_events[0]["data"]["created"] == 1
    recovered = probe(directory, "retry")
    completed_task(recovered)
    assert recovered["pid"] != crashed["pid"]
    assert task_ids(recovered) == committed_ids
    assert [event for event in recovered["events"] if event["event"] == "proposal_execution_committed"] == committed_events
    for _ in range(2):
        repeated = probe(directory, "approve")
        assert task_ids(repeated) == committed_ids
        assert repeated["table_counts"]["tasks"] == 1
    with sqlite3.connect(directory / "business.sqlite") as connection:
        unique_indexes = [row for row in connection.execute("PRAGMA index_list(tasks)") if row[2]]
        assert unique_indexes


def test_edit_then_old_waiting_checkpoint_uses_current_business_version(tmp_path):
    """AT-042 AT-027 L3: stale graph hash is rejected and new approval executes edited owner."""
    directory = tmp_path / "stale-checkpoint"
    original = probe(directory, "start")
    old_hash = original["proposal"]["proposal_hash"]
    edited = probe(directory, "edit")
    assert edited["proposal"]["revision"] == 2
    assert edited["checkpoint_hash"] == old_hash
    assert edited["proposal"]["proposal_hash"] != old_hash
    denied = probe(directory, "approve", "--approval-hash", old_hash, "--revision", "1", expected=2)
    assert denied["error"] == "Conflict"
    untouched = probe(directory, "inspect")
    assert untouched["tasks"] == []
    forged = probe(directory, "forged-resume")
    assert forged["forged_error"] == "NodeExecutionError"
    assert forged["proposal"]["decision"] is None
    assert forged["tasks"] == []
    done = probe(directory, "approve")
    completed_task(done, owner="小李")
    assert done["table_counts"]["proposal_revisions"] == 2
    assert done["checkpoint_hash"] == done["proposal"]["proposal_hash"]
    assert done["proposal"]["actions"][0]["field_support"]["owner"]["origin"] == "human_override"
    # The attempted mutable graph payload above never gained durable approval authority.
    repeated = probe(directory, "approve")
    assert task_ids(repeated) == task_ids(done)


@pytest.mark.parametrize("approved", [False, True])
def test_actual_legacy_database_additive_migration_is_repeatable(tmp_path, approved):
    """AT-043 L3: authentic baseline SQLite rows/hash/approval survive two additive opens."""
    directory = tmp_path / ("legacy-approved" if approved else "legacy-pending")
    restore_legacy(directory, approved=approved)
    with sqlite3.connect(directory / "business.sqlite") as connection:
        before = {table: connection.execute(f"SELECT * FROM {table}").fetchall()
                  for table in ("meetings", "chunks", "runs", "proposals", "events", "tasks")}
        original_hash = before["proposals"][0][2]
    first = probe(directory, "inspect")
    second = probe(directory, "inspect")
    assert first["table_counts"] == second["table_counts"]
    assert first["proposal"]["proposal_hash"] == second["proposal"]["proposal_hash"] == original_hash
    with sqlite3.connect(directory / "business.sqlite") as connection:
        for table, rows in before.items():
            assert connection.execute(f"SELECT * FROM {table}").fetchall() == rows
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("approved", [False, True])
def test_actual_legacy_waiting_graph_recovers_without_new_run_or_checkpoint_loss(tmp_path, approved):
    """AT-044 L3: the baseline approval node/checkpoint and unchanged hash remain compatible."""
    directory = tmp_path / ("legacy-approved-graph" if approved else "legacy-pending-graph")
    restore_legacy(directory, approved=approved)
    before = probe(directory, "inspect")
    assert before["checkpoint_next"] == ["approval"]
    assert "task_type" not in before["checkpoint_state_keys"]
    if not approved:
        waiting = probe(directory, "retry")
        assert waiting["tasks"] == []
        assert waiting["run"]["status"] == "awaiting_approval"
    done = probe(directory, "retry" if approved else "approve")
    completed_task(done)
    assert done["run"]["run_id"] == before["run"]["run_id"]
    assert done["proposal"]["proposal_hash"] == before["proposal"]["proposal_hash"]
    assert done["table_counts"]["runs"] == 1
    assert len(done["events"]) >= len(before["events"])
    with sqlite3.connect(directory / "checkpoints.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] > 6


def test_stopped_dual_database_backup_api_restore_preserves_approval_and_tasks(tmp_path):
    """AT-045 L3: stopped writers, Backup API for both DBs, common manifest, new-process restore."""
    directory = tmp_path / "backup-original"
    probe(directory, "start")
    original = probe(directory, "approve")
    completed_task(original)
    # Each probe has exited and closed Workflow: business writes AND graph advances are stopped.
    backup = tmp_path / "backup-snapshot"
    backup.mkdir()
    manifest = {"run_id": original["run"]["run_id"], "hash": original["proposal"]["proposal_hash"],
                "task_ids": sorted(task_ids(original)), "writers_stopped": True,
                "warning": "Restoring this pair after new writes would discard those later records."}
    for name in ("business", "checkpoints"):
        with sqlite3.connect(directory / f"{name}.sqlite") as source:
            with sqlite3.connect(backup / f"{name}.sqlite") as destination:
                source.backup(destination)
                assert destination.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    (backup / "recovery_manifest.json").write_text(json.dumps(manifest))
    restored = tmp_path / "backup-restored"
    restored.mkdir()
    for name in ("business", "checkpoints"):
        with sqlite3.connect(backup / f"{name}.sqlite") as source:
            with sqlite3.connect(restored / f"{name}.sqlite") as destination:
                source.backup(destination)
    reopened = probe(restored, "inspect")
    assert reopened["proposal"] == original["proposal"]
    assert reopened["tasks"] == original["tasks"]
    assert reopened["events"] == original["events"]
    assert reopened["checkpoint_next"] == original["checkpoint_next"] == []
    assert reopened["checkpoint_hash"] == manifest["hash"]
    assert reopened["run"]["run_id"] == manifest["run_id"]
    replayed = probe(restored, "approve")
    completed_task(replayed)
    assert task_ids(replayed) == set(manifest["task_ids"])


def test_two_new_processes_repeating_approval_create_one_task(tmp_path):
    """AT-026 L3: concurrent approvals in separate interpreters return identical real task IDs."""
    directory = tmp_path / "concurrent-approvals"
    probe(directory, "start")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(probe, directory, "approve") for _ in range(2)]
        results = [future.result(timeout=45) for future in futures]
    assert results[0]["pid"] != results[1]["pid"]
    for result in results:
        completed_task(result)
    assert task_ids(results[0]) == task_ids(results[1])
    store = Store(directory / "business.sqlite")
    try:
        assert {task["task_id"] for task in store.list_tasks("local")} == task_ids(results[0])
    finally:
        store.close()


@pytest.mark.parametrize("attempt", range(3))
def test_barrier_synchronized_process_edit_vs_old_approval_has_single_cas_winner(tmp_path, attempt):
    """AT-030 L3: real-process barrier repeats edit/old approval race; no mixed parameters."""
    directory = tmp_path / f"edit-approval-race-{attempt}"
    waiting = probe(directory, "start")
    old_hash = waiting["proposal"]["proposal_hash"]
    barrier = tmp_path / f"barrier-{attempt}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        edit = pool.submit(probe, directory, "edit", "--barrier-path", str(barrier), expected={0, 2})
        approve = pool.submit(probe, directory, "approve", "--barrier-path", str(barrier),
                              "--approval-hash", old_hash, "--revision", "1", expected={0, 2})
        results = [edit.result(timeout=45), approve.result(timeout=45)]
    assert results[0]["pid"] != results[1]["pid"]
    assert sum(result.get("error") == "Conflict" for result in results) == 1
    state = probe(directory, "inspect")
    if "error" in results[0]:
        completed_task(state)
        assert state["proposal"]["revision"] == 1
        assert state["proposal"]["proposal_hash"] == old_hash
    else:
        assert state["proposal"]["revision"] == 2
        assert state["tasks"] == []
        completed_task(probe(directory, "approve"), owner="小李")


def test_actual_legacy_failed_draft_checkpoint_retries_in_new_process(tmp_path):
    """AT-044 L3: an actual pre-refactor failed draft checkpoint resumes the same run safely."""
    directory = tmp_path / "legacy-failed-graph"
    restore_legacy(directory, failed=True)
    before = probe(directory, "inspect")
    assert before["run"]["status"] == "failed"
    assert before["checkpoint_next"] == ["draft"]
    recovered = probe(directory, "retry")
    assert recovered["run"]["run_id"] == before["run"]["run_id"]
    assert recovered["run"]["status"] == "awaiting_approval", recovered["run"]
    assert recovered["tasks"] == []
    assert recovered["table_counts"]["runs"] == 1
    assert len(recovered["events"]) > len(before["events"])
    completed_task(probe(directory, "approve"))


def test_reserved_model_request_remains_charged_after_hard_exit(tmp_path):
    """AT-014 L3: unknown request results remain charged; new-process attempts exhaust frozen cap."""
    directory = tmp_path / "budget-reservation-crash"
    first = probe(directory, "start", "--max-model-calls", "12", "--crash-model-stage", "plan", expected=CRASH_EXIT)
    before = probe(directory, "inspect")
    budget_before = before["durable"]["budget"]["model_calls"]
    assert budget_before["used"] > 0
    assert budget_before["limit"] == 12
    stages_before = [op for op in before["durable"]["operations"] if op["kind"] == "stages"]
    assert len(stages_before) == 1 and stages_before[0]["status"] == "reserved"
    second = probe(directory, "retry", "--crash-model-stage", "plan", expected=CRASH_EXIT)
    assert first["pid"] != second["pid"]
    after = probe(directory, "inspect")
    assert after["durable"]["budget"]["model_calls"]["used"] > budget_before["used"]
    assert after["durable"]["budget"]["model_calls"]["used"] == 12
    exhausted = probe(directory, "retry")
    assert exhausted["run"]["status"] == "budget_exhausted", exhausted["run"]
    assert exhausted["durable"]["budget"]["model_calls"] == {"limit": 12, "used": 12}
    assert exhausted["tasks"] == [] and exhausted["proposal"] is None
    repeated = probe(directory, "retry", "--max-model-calls", "999")
    assert repeated["run"]["status"] == "budget_exhausted"
    assert repeated["durable"]["budget"]["model_calls"] == {"limit": 12, "used": 12}


def test_committed_model_result_before_checkpoint_is_reused_after_hard_exit(tmp_path):
    """AT-014 L3: committed stage result is reused, preserving its original operation and budget."""
    directory = tmp_path / "model-result-crash"
    crashed = probe(directory, "start", "--crash-after", "complete_operation", expected=CRASH_EXIT)
    assert crashed["boundary"] == "complete_operation"
    before = probe(directory, "inspect")
    assert before["checkpoint_next"] == ["plan"]
    saved = [op for op in before["durable"]["operations"] if op["kind"] == "stages"]
    assert len(saved) == 1 and saved[0]["status"] == "completed"
    recovered = probe(directory, "retry")
    assert recovered["run"]["status"] == "awaiting_approval", recovered["run"]
    plan_ops = [op for op in recovered["durable"]["operations"]
                if op["kind"] == "stages" and op["operation_key"].startswith("stage:plan:")]
    assert plan_ops == saved
    assert any(event["event"] == "stage.reused" and event["data"]["stage"] == "plan"
               for event in recovered["events"])
    before_reservations = [op for op in before["durable"]["operations"] if op["kind"] == "model_calls"]
    replay_reservations = [op for op in recovered["durable"]["operations"]
                           if op["kind"] == "model_calls" and "stage:plan:" in op["operation_key"]]
    assert replay_reservations == before_reservations
    assert recovered["tasks"] == []


def test_old_graph_flag_cannot_bypass_current_versioned_execution(tmp_path):
    """AT-044 L3: an old-style state cannot route a versioned proposal into legacy authority."""
    directory = tmp_path / "old-state-bypass"
    waiting = probe(directory, "start")
    modified = probe(directory, "legacy-state")
    assert modified["proposal"]["proposal_hash"] == waiting["proposal"]["proposal_hash"]
    denied = probe(directory, "approve")
    assert denied["run"]["status"] in {"failed", "needs_migration"}
    assert denied["tasks"] == []
    assert denied["table_counts"]["runs"] == 1
    assert denied["table_counts"]["proposal_revisions"] == 1
    assert denied["proposal"]["status"] == "approved"
    assert denied["run"]["error"] is not None

def test_slow_checkpoint_reaches_execute_before_a_committed_task_can_exit(tmp_path):
    """AT-041 L3: delayed checkpoint I/O cannot outrun a task and its crash boundary."""
    directory = tmp_path / "slow-checkpoint-commit"
    probe(directory, "start")
    crash = probe(directory, "approve", "--slow-checkpoint", "--crash-after", "execute_proposal",
                  expected=CRASH_EXIT)
    assert (directory / "checkpoint-started").exists()
    assert (directory / "checkpoint-persisted").exists()
    before = probe(directory, "inspect")
    assert before["checkpoint_next"] == ["execute"]
    ids = {t["task_id"] for t in crash["committed_result"]}
    assert len(ids) == 1 and task_ids(before) == ids
    commits = [event for event in before["events"] if event["event"] == "proposal_execution_committed"]
    assert len(commits) == 1
    for step in ("retry", "approve"):
        restored = probe(directory, step)
        completed_task(restored)
        assert task_ids(restored) == ids
        assert [event for event in restored["events"]
                if event["event"] == "proposal_execution_committed"] == commits
