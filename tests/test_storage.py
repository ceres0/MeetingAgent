import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest

from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "business.sqlite")


def meeting(store, workspace="alpha", transcript="小王：我负责整理接口，下周五提交。\n小李：我负责更新文档。"):
    return store.create_meeting(workspace, MeetingInput(
        title="研发例会", meeting_date=date(2026, 9, 9), transcript=transcript,
    ))


def run(store, workspace="alpha", *, mode="actions", key="request-1", meeting_id=None):
    meeting_id = meeting_id or meeting(store, workspace)["meeting_id"]
    return store.create_run(workspace, RunRequest(
        meeting_id=meeting_id, question="列出负责人和行动项", mode=mode, idempotency_key=key,
    ))[0]


def actions():
    return [{"title": "整理接口", "owner": "小王", "due_date": "下周五",
             "citations": [{"chunk_id": "test-chunk", "quote": "小王：我负责整理接口，下周五提交。"}]},
            {"title": "更新文档", "owner": "小李", "due_date": None,
             "citations": [{"chunk_id": "test-chunk-2", "quote": "小李：我负责更新文档。"}]}]


def test_original_text_and_offsets_survive_database_roundtrip(store):
    transcript = "  小王：保留空白。\r\n\n小李：UTF-8 字符和 emoji 🦉。  \n"
    created = meeting(store, transcript=transcript)
    loaded = store.get_meeting("alpha", created["meeting_id"])
    chunks = store.get_chunks("alpha", created["meeting_id"])
    assert loaded["transcript"] == transcript
    assert "".join(chunk.text for chunk in chunks) == transcript
    for chunk in chunks:
        assert transcript[chunk.char_start:chunk.char_end] == chunk.text
    assert chunks[0].text.startswith("  小王：")
    assert chunks[0].line_start == 1
    assert chunks[-1].line_end == 3


def test_every_resource_operation_is_scoped(store):
    created = meeting(store)
    current = run(store, meeting_id=created["meeting_id"])
    proposal = store.save_proposal("alpha", current["run_id"], actions())
    store.append_event("alpha", current["run_id"], "test", {"scope": "alpha"})
    run_id, digest = current["run_id"], proposal["proposal_hash"]
    operations = [
        lambda: store.get_meeting("beta", created["meeting_id"]),
        lambda: store.get_chunks("beta", created["meeting_id"]),
        lambda: store.create_run("beta", RunRequest(meeting_id=created["meeting_id"], question="跨范围")),
        lambda: store.get_run("beta", run_id),
        lambda: store.update_run("beta", run_id, status="completed"),
        lambda: store.append_event("beta", run_id, "forged", {}),
        lambda: store.list_events("beta", run_id),
        lambda: store.save_proposal("beta", run_id, actions()),
        lambda: store.get_proposal("beta", run_id),
        lambda: store.decide_proposal("beta", run_id, digest, "approve"),
        lambda: store.execute_proposal("beta", run_id, digest),
    ]
    for operation in operations:
        with pytest.raises(NotFound):
            operation()
    assert store.list_meetings("beta") == []
    assert store.list_tasks("beta") == []
    assert store.get_run("alpha", run_id)["status"] == "pending"
    assert len(store.list_events("alpha", run_id)) == 1
    assert store.get_proposal("alpha", run_id)["status"] == "pending"


def test_idempotency_binds_key_to_full_input_and_workspace(store):
    first = meeting(store)
    request = RunRequest(meeting_id=first["meeting_id"], question="问题一", idempotency_key="same-key")
    original, created = store.create_run("alpha", request)
    repeated, again = store.create_run("alpha", request)
    assert created and not again
    assert repeated == original
    for changes in ({"question": "问题二"}, {"mode": "actions"}, {"meeting_id": "other-meeting"}):
        with pytest.raises(Conflict):
            store.create_run("alpha", request.model_copy(update=changes))
    beta = meeting(store, "beta")
    independent, created = store.create_run("beta", request.model_copy(update={"meeting_id": beta["meeting_id"]}))
    assert created and independent["run_id"] != original["run_id"]


def test_concurrent_identical_request_creates_one_run(store):
    first = meeting(store)
    request = RunRequest(meeting_id=first["meeting_id"], question="问题", idempotency_key="concurrent")
    barrier = Barrier(8)

    def create(_):
        barrier.wait()
        return store.create_run("alpha", request)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(create, range(8)))
    assert sum(created for _, created in results) == 1
    assert len({result["run_id"] for result, _ in results}) == 1


def test_approval_requires_reviewed_hash_and_is_immutable(store):
    run_id = run(store)["run_id"]
    proposal = store.save_proposal("alpha", run_id, actions())
    digest = proposal["proposal_hash"]
    assert store.save_proposal("alpha", run_id, actions()) == proposal
    altered = actions()
    altered[0]["title"] = "未审阅的新任务"
    with pytest.raises(Conflict):
        store.save_proposal("alpha", run_id, altered)
    with pytest.raises(Forbidden):
        store.execute_proposal("alpha", run_id, digest)
    with pytest.raises(Conflict):
        store.decide_proposal("alpha", run_id, "0" * 64, "approve")
    approved = store.decide_proposal("alpha", run_id, digest, "approve")
    assert approved["status"] == "approved"
    assert store.decide_proposal("alpha", run_id, digest, "approve") == approved
    assert store.save_proposal("alpha", run_id, actions()) == approved
    with pytest.raises(Conflict):
        store.decide_proposal("alpha", run_id, digest, "reject")
    executed = store.execute_proposal("alpha", run_id, digest)
    assert store.execute_proposal("alpha", run_id, digest) == executed
    assert store.decide_proposal("alpha", run_id, digest, "approve")["status"] == "executed"
    with pytest.raises(Conflict):
        store.execute_proposal("alpha", run_id, "0" * 64)
    with pytest.raises(Conflict):
        store.decide_proposal("alpha", run_id, digest, "reject")


def test_approve_reject_race_has_single_durable_decision(store):
    run_id = run(store)["run_id"]
    digest = store.save_proposal("alpha", run_id, actions())["proposal_hash"]
    barrier = Barrier(2)

    def decide(decision):
        barrier.wait()
        try:
            return store.decide_proposal("alpha", run_id, digest, decision)["decision"]
        except Conflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(decide, ["approve", "reject"]))
    assert results.count("conflict") == 1
    assert store.get_proposal("alpha", run_id)["decision"] in results


def test_rejected_and_qa_runs_cannot_execute(store):
    run_id = run(store)["run_id"]
    digest = store.save_proposal("alpha", run_id, actions())["proposal_hash"]
    rejected = store.decide_proposal("alpha", run_id, digest, "reject")
    assert store.decide_proposal("alpha", run_id, digest, "reject") == rejected
    with pytest.raises(Conflict):
        store.decide_proposal("alpha", run_id, digest, "approve")
    with pytest.raises(Forbidden):
        store.execute_proposal("alpha", run_id, digest)
    qa_id = run(store, mode="qa", key="qa")["run_id"]
    with pytest.raises(Forbidden):
        store.save_proposal("alpha", qa_id, actions())
    assert store.list_tasks("alpha") == []


def test_concurrent_execution_and_restart_return_identical_tasks(store):
    run_id = run(store)["run_id"]
    digest = store.save_proposal("alpha", run_id, actions())["proposal_hash"]
    store.decide_proposal("alpha", run_id, digest, "approve")
    # A new Store demonstrates that approval authority is persisted, not in RAM.
    reopened = Store(store.path)
    barrier = Barrier(10)

    def execute(_):
        barrier.wait()
        return reopened.execute_proposal("alpha", run_id, digest)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(execute, range(10)))
    assert all(result == results[0] for result in results)
    assert len(results[0]) == len(actions())
    assert len(store.list_tasks("alpha")) == 2
    assert store.list_tasks("beta") == []
    assert Store(store.path).execute_proposal("alpha", run_id, digest) == results[0]


def test_partial_task_insert_failure_rolls_back_effects_and_execution_marker(store):
    run_id = run(store)["run_id"]
    digest = store.save_proposal("alpha", run_id, actions())["proposal_hash"]
    store.decide_proposal("alpha", run_id, digest, "approve")
    with sqlite3.connect(store.path) as connection:
        connection.execute("""CREATE TRIGGER fail_second_task BEFORE INSERT ON tasks
            WHEN NEW.action_index = 1 BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.execute_proposal("alpha", run_id, digest)
    assert store.list_tasks("alpha") == []
    assert store.get_proposal("alpha", run_id)["status"] == "approved"
    with sqlite3.connect(store.path) as connection:
        connection.execute("DROP TRIGGER fail_second_task")
    assert len(store.execute_proposal("alpha", run_id, digest)) == 2


def test_missing_owner_prevents_all_effects(store):
    run_id = run(store)["run_id"]
    missing = actions()
    missing[1]["owner"] = None
    digest = store.save_proposal("alpha", run_id, missing)["proposal_hash"]
    store.decide_proposal("alpha", run_id, digest, "approve")
    with pytest.raises(Forbidden):
        store.execute_proposal("alpha", run_id, digest)
    assert store.list_tasks("alpha") == []


def test_json_state_and_event_replay_survive_restart(store):
    run_id = run(store)["run_id"]
    result = {"draft": {"answer": "保留证据"}, "usage": [{"input_tokens": 12}]}
    store.update_run("alpha", run_id, status="failed", result=result, error={"code": "provider_error"})
    one = store.append_event("alpha", run_id, "retrieve", {"chunks": 2})
    two = store.append_event("alpha", run_id, "failed", {"code": "provider_error"})
    reopened = Store(store.path)
    loaded = reopened.get_run("alpha", run_id)
    assert loaded["result"] == result
    assert loaded["error"] == {"code": "provider_error"}
    assert reopened.list_events("alpha", run_id, after=one["id"]) == [two]
    assert reopened.list_events("alpha", run_id, after=two["id"]) == []
    json.dumps(loaded)
    with pytest.raises(ValueError):
        store.update_run("alpha", run_id, workspace_id_override="beta")


def test_sqlite_foreign_keys_prevent_cross_workspace_inserts(store):
    created = meeting(store)
    with store._connection(write=True) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?)",
            ("forged", "beta", created["meeting_id"], 0, "forged", 1, 1, 0, 6),
        )
