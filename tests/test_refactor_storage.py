"""Real SQLite acceptance tests using the supplied synthetic fixture package."""

import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest

from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store, _hash

FIXTURES = {item["id"]: item for item in json.loads(
    (Path(__file__).parents[1] / "docs/refactor_plan/synthetic_meetings.json").read_text()
)["meetings"]}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "business.sqlite")


def prepared(store, fixture_id="FX05", *, existing_meeting=None, key=None):
    fixture = FIXTURES[fixture_id]
    meeting = existing_meeting or store.create_meeting("alpha", MeetingInput(
        title=fixture["title"], transcript=fixture["source_text"],
        meeting_date=fixture["meeting_datetime"][:10],
        meeting_timezone=fixture["meeting_timezone"],
    ))
    run = store.create_run("alpha", RunRequest(meeting_id=meeting["meeting_id"],
        question=fixture["queries"][0], mode="actions", **({"idempotency_key": key} if key else {})))[0]
    store.initialize_refactor_run("alpha", run["run_id"], {"task_type": "targeted_actions"},
        {"model_calls": 2, "content_repair": 1, "supplemental_retrieval": 1})
    chunks = [chunk.model_copy(update={"workspace_id": "alpha", "source_revision": meeting["source_revision"]})
              for chunk in store.get_chunks("alpha", meeting["meeting_id"])]
    units = build_evidence_units(chunks, max_unit_chars=400)
    store.register_run_evidence("alpha", run["run_id"], chunks, units)
    return meeting, run, units


def action(units, title="提交测试报告", owner="小王", *, source_quote=None, condition=None):
    unit = next(unit for unit in units if (source_quote or title) in unit["quote"])
    citation = {key: unit[key] for key in ("chunk_id", "quote", "workspace_id", "meeting_id", "source_revision", "char_start", "char_end", "line_start", "line_end")}
    citation["evidence_id"] = unit["unit_id"]
    fields = ["title", "owner"] + (["condition"] if condition else [])
    return {"title": title, "owner": owner, "due_date": None,
        "source_action_quote": source_quote or title,
        "condition": condition, "semantic_status": "conditional" if condition else "confirmed",
        "condition_status": "unmet" if condition else "unknown", "citations": [citation],
        "field_support": {field: {"origin": "meeting_explicit", "support": "supported", "supporting_evidence_ids": [unit["unit_id"]]} for field in fields}}


def basic_action(units):
    return action(units, source_quote=FIXTURES["FX05"]["source_text"].splitlines()[0])


def approve(store, run_id, proposal, actor="service:alpha"):
    return store.decide_proposal("alpha", run_id, proposal["proposal_hash"], "approve",
        revision=proposal["revision"], actor_id=actor)


def execute(store, run_id, proposal, actor="service:alpha"):
    return store.execute_proposal("alpha", run_id, proposal["proposal_hash"],
        revision=proposal["revision"], actor_id=actor)


def edit(store, run_id, proposal, patches, key="edit-1", **kwargs):
    return store.edit_proposal("alpha", run_id, base_revision=proposal["revision"],
        base_hash=proposal["proposal_hash"], patches=patches,
        reason=FIXTURES["FX05"]["human_revision_example"]["reason"],
        idempotency_key=key, actor_id="service:alpha", **kwargs)


def test_human_multifield_edit_is_new_immutable_revision(store):
    """AT-025 AT-027 AT-028 L3: owner/date edits persist human events, old hash fails, replay does not add revisions."""
    _, run, units = prepared(store)
    old = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    patch = {old["actions"][0]["item_id"]: {"owner": "小李", "due_date": "2026-10-19"}}
    new = edit(store, run["run_id"], old, patch)
    assert new["revision"] == 2 and new["proposal_hash"] != old["proposal_hash"]
    assert new["actions"][0]["owner"] == "小李"
    assert len(new["human_changes"]) == 2
    for field in ("owner", "due_date"):
        support = new["actions"][0]["field_support"][field]
        assert support["origin"] == "human_override"
        assert support["supporting_evidence_ids"] == []
        assert support["human_change_event_id"] in {row["event_id"] for row in new["human_changes"]}
    assert edit(store, run["run_id"], old, patch) == new
    history = store.list_proposal_versions("alpha", run["run_id"])
    assert len(history) == 2
    assert history[0]["actions"] == old["actions"] and history[0]["status"] == "superseded"
    with pytest.raises(Conflict):
        approve(store, run["run_id"], old)
    with pytest.raises(Conflict):
        edit(store, run["run_id"], old, {"item_1": {"owner": "另一人"}})
    approve(store, run["run_id"], new)
    task = execute(store, run["run_id"], new)[0]
    assert task["owner"] == "小李" and task["due_date"] == "2026-10-19"
    assert task["proposal_revision"] == 2 and task["approved_by"] == "service:alpha"


def test_repeated_approval_and_concurrent_execution_create_one_task(store):
    """AT-026 L3: repeated approvals and concurrent executions return one persisted task ID and one event."""
    _, run, units = prepared(store)
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    assert approve(store, run["run_id"], proposal) == approve(store, run["run_id"], proposal)
    barrier = Barrier(5)

    def finish(_):
        barrier.wait()
        return execute(Store(store.path), run["run_id"], proposal)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(finish, range(5)))
    assert all(result == results[0] for result in results)
    assert len(store.list_tasks("alpha")) == 1
    events = store.list_events("alpha", run["run_id"])
    assert len([event for event in events if event["event"] == "proposal_execution_committed"]) == 1


def test_principal_workspace_and_target_are_rechecked(store):
    """AT-029 L3: missing/different principal, scope, target, and revoked execution authorization cannot write tasks."""
    _, run, units = prepared(store)
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    with pytest.raises(Forbidden):
        store.decide_proposal("alpha", run["run_id"], proposal["proposal_hash"], "approve")
    with pytest.raises(NotFound):
        store.decide_proposal("beta", run["run_id"], proposal["proposal_hash"], "approve", actor_id="service:beta")
    approve(store, run["run_id"], proposal)
    with pytest.raises(Conflict):
        approve(store, run["run_id"], proposal, "other:principal")
    with pytest.raises(Forbidden):
        execute(store, run["run_id"], proposal, "other:principal")
    with pytest.raises(Forbidden):
        store.execute_proposal("alpha", run["run_id"], proposal["proposal_hash"], actor_id="service:alpha", authorized=False)
    with pytest.raises(Forbidden):
        store.execute_proposal("alpha", run["run_id"], proposal["proposal_hash"], actor_id="service:alpha", execution_target="external")
    assert store.list_tasks("alpha") == []


def test_edit_approval_race_has_one_legal_winner(store):
    """AT-030 L3: concurrent editing and approving the same base yields one transaction winner."""
    _, run, units = prepared(store)
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    barrier = Barrier(2)

    def race(which):
        barrier.wait()
        try:
            if which == "edit":
                edit(store, run["run_id"], proposal, {"item_1": {"owner": "小李"}})
            else:
                approve(store, run["run_id"], proposal)
            return which
        except Conflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(race, ["edit", "approve"]))
    assert outcomes.count("conflict") == 1
    current = store.get_proposal("alpha", run["run_id"])
    assert (current["revision"], current["status"]) in {(1, "approved"), (2, "awaiting_approval")}
    assert store.list_tasks("alpha") == []


@pytest.mark.parametrize("invalidator", ["expired", "cancelled", "source_changed"])
def test_expiry_cancellation_and_changed_source_stop_effects(store, invalidator):
    """AT-031 L3: each invalidation refuses approval/execution with no local task effects."""
    _, run, units = prepared(store)
    expiry = (datetime.now(UTC) - timedelta(seconds=5)).isoformat() if invalidator == "expired" else None
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)], expires_at=expiry)
    if invalidator == "cancelled":
        approve(store, run["run_id"], proposal)
        store.cancel_proposal("alpha", run["run_id"], base_revision=1, base_hash=proposal["proposal_hash"], reason="取消执行", actor_id="service:alpha")
    elif invalidator == "source_changed":
        approve(store, run["run_id"], proposal)
        with sqlite3.connect(store.path) as connection:
            connection.execute("UPDATE meetings SET transcript=transcript || '后来取消。' WHERE meeting_id=?", (run["meeting_id"],))
    with pytest.raises((Conflict, Forbidden)):
        approve(store, run["run_id"], proposal)
    with pytest.raises((Conflict, Forbidden)):
        execute(store, run["run_id"], proposal)
    assert store.list_tasks("alpha") == []


def test_selected_items_and_multiitem_edits_are_hash_bound(store):
    """AT-032 L3: only hashed selected items execute; per-field events survive editing two independent actions."""
    _, run, units = prepared(store, "FX07")
    actions = [action(units, title="整理测试记录", owner="小林"), action(units, title="更新操作指南", owner="小林")]
    old = store.save_versioned_proposal("alpha", run["run_id"], actions)
    new = edit(store, run["run_id"], old, {"item_1": {"owner": "小李"}, "item_2": {"owner": "小张"}}, selected_item_ids=["item_2"])
    assert new["selected_item_ids"] == ["item_2"] and new["proposal_hash"] != old["proposal_hash"]
    assert len(new["human_changes"]) == 2
    approve(store, run["run_id"], new)
    tasks = execute(store, run["run_id"], new)
    assert len(tasks) == 1 and tasks[0]["title"] == "更新操作指南" and tasks[0]["owner"] == "小张"


def test_unmet_condition_remains_blocked_after_approval(store):
    """AT-019 AT-032 L3: selection and approval do not erase an unmet prerequisite."""
    _, run, units = prepared(store, "FX03")
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [action(units, "联系供应商报价", condition="预算批准")])
    approve(store, run["run_id"], proposal)
    tasks = execute(store, run["run_id"], proposal)
    assert len(tasks) == 1 and tasks[0]["status"] == "blocked_condition"
    assert tasks[0]["condition"] == "预算批准" and tasks[0]["condition_status"] == "unmet"


@pytest.mark.parametrize("condition_status", ["fulfilled", "waived_by_human"])
def test_human_condition_confirmation_has_separate_provenance(store, condition_status):
    """AT-033 L3: a separate authenticated revision can confirm/waive a condition without changing its meeting source."""
    _, run, units = prepared(store, "FX03")
    old = store.save_versioned_proposal("alpha", run["run_id"], [action(units, "联系供应商报价", condition="预算批准")])
    revised = edit(store, run["run_id"], old, {"item_1": {"condition_status": condition_status}})
    approve(store, run["run_id"], revised)
    task = execute(store, run["run_id"], revised)[0]
    assert task["status"] == "open"
    assert task["condition"] == "预算批准" and task["condition_status"] == condition_status
    assert task["field_support"]["condition_status"]["origin"] == "human_override"
    assert store.list_proposal_versions("alpha", run["run_id"])[0]["actions"][0]["condition_status"] == "unmet"


@pytest.mark.parametrize("executed", [False, True])
def test_approved_content_cannot_be_edited(store, executed):
    """AT-034 L3: approval and execution both prevent in-place/new-revision edits of their family."""
    _, run, units = prepared(store)
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    approve(store, run["run_id"], proposal)
    if executed:
        execute(store, run["run_id"], proposal)
    with pytest.raises(Conflict):
        edit(store, run["run_id"], proposal, {"item_1": {"owner": "小李"}})
    assert len(store.list_proposal_versions("alpha", run["run_id"])) == 1


def test_cross_run_same_source_different_title_is_already_created(store):
    """AT-035 AT-038 L3: source quote anchors deduplicate paraphrased titles, preview differences, and never update an old task."""
    meeting, run, units = prepared(store)
    first = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    approve(store, run["run_id"], first)
    original = execute(store, run["run_id"], first)[0]
    _, second_run, second_units = prepared(store, existing_meeting=meeting)
    proposed = basic_action(second_units)
    proposed["title"] = "测试报告提交"
    second = store.save_versioned_proposal("alpha", second_run["run_id"], [proposed])
    revised = edit(store, second_run["run_id"], second, {"item_1": {"owner": "小李"}})
    relation = revised["source_relations"]["item_1"]
    assert relation["status"] == "already_created" and relation["task_id"] == original["task_id"]
    assert relation["differences"]["owner"] == {"existing": "小王", "proposed": "小李"}
    approve(store, second_run["run_id"], revised)
    result = execute(store, second_run["run_id"], revised)[0]
    assert result["already_created"] is True and result["task_id"] == original["task_id"]
    assert result["owner"] == "小王"
    assert len(store.list_tasks("alpha")) == 1


def test_two_tasks_in_same_source_sentence_do_not_merge(store):
    """AT-036 L3: two unique source phrases in one supplied citation get distinct source IDs and tasks."""
    _, run, units = prepared(store, "FX07")
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [
        action(units, "整理测试记录", "小林"), action(units, "更新操作指南", "小林"),
    ])
    approve(store, run["run_id"], proposal)
    tasks = execute(store, run["run_id"], proposal)
    assert len(tasks) == 2 and len({task["source_action_id"] for task in tasks}) == 2
    assert {task["title"] for task in tasks} == {"整理测试记录", "更新操作指南"}


def test_unknown_source_identity_is_visible_and_does_not_create(store):
    """AT-037 L3: a paraphrase without a proven source discriminator is marked for review before approval and has no effects."""
    _, run, units = prepared(store)
    proposed = basic_action(units)
    proposed["title"] = "测试报告提交"
    proposed["source_action_quote"] = None
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [proposed])
    assert proposal["source_relations"]["item_1"]["status"] == "possible_duplicate"
    approve(store, run["run_id"], proposal)
    receipt = execute(store, run["run_id"], proposal)
    assert receipt[0]["status"] == "possible_duplicate" and receipt[0]["task_id"] is None
    assert store.list_tasks("alpha") == []


def test_source_snapshot_and_offsets_never_drift(store):
    """AT-022 AT-050 L3: source snapshots retain original Unicode/emoji spans after live source corruption; execution refuses the new source."""
    meeting, run, units = prepared(store, "FX07")
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [action(units, "整理测试记录", "小林")])
    approve(store, run["run_id"], proposal)
    citation = proposal["actions"][0]["citations"][0]
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE meetings SET transcript='替换全文🙂' WHERE meeting_id=?", (meeting["meeting_id"],))
    reopened = Store(store.path)
    original = reopened.get_source_version("alpha", meeting["meeting_id"], meeting["source_revision"])
    assert original["transcript"] == FIXTURES["FX07"]["source_text"]
    assert original["transcript"][citation["char_start"]:citation["char_end"]] == citation["quote"]
    assert reopened.get_meeting("alpha", meeting["meeting_id"])["source_revision"] != meeting["source_revision"]
    with pytest.raises(Conflict):
        execute(reopened, run["run_id"], proposal)
    assert reopened.list_tasks("alpha") == []


def test_migration_preserves_legacy_hash_and_backfills_once(store):
    """AT-043 L3: repeat additive initialization preserves legacy approval hashes and yields one frozen source record."""
    fixture = FIXTURES["FX05"]
    meeting = store.create_meeting("alpha", MeetingInput(title=fixture["title"], transcript=fixture["source_text"]))
    run = store.create_run("alpha", RunRequest(meeting_id=meeting["meeting_id"], question="任务", mode="actions"))[0]
    chunk = store.get_chunks("alpha", meeting["meeting_id"])[0]
    legacy_action = {"title": "提交测试报告", "owner": "小王", "due_date": None,
                     "citations": [{"chunk_id": chunk.chunk_id, "quote": chunk.text}]}
    old = store.save_proposal("alpha", run["run_id"], [legacy_action])
    assert old["proposal_hash"] == _hash([legacy_action])
    store.decide_proposal("alpha", run["run_id"], old["proposal_hash"], "approve")
    for _ in range(3):
        reopened = Store(store.path)
        assert reopened.get_proposal("alpha", run["run_id"])["proposal_hash"] == old["proposal_hash"]
        assert reopened.save_proposal("alpha", run["run_id"], [legacy_action])["proposal_hash"] == old["proposal_hash"]
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM source_versions").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM legacy_run_sources").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert len(reopened.execute_proposal("alpha", run["run_id"], old["proposal_hash"])) == 1


def test_reserved_budget_survives_new_process_and_has_no_refund(store):
    """AT-014 AT-015 L3: process death after reservation consumes budget, input changes conflict, and completed results cache durably."""
    _, run, _ = prepared(store)
    script = "from meeting_agent.storage import Store; import os,sys; s=Store(sys.argv[1]); s.reserve_operation('alpha',sys.argv[2],'draft:1','input-A'); os._exit(73)"
    import os
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1] / "src"))
    result = subprocess.run([sys.executable, "-c", script, store.path, run["run_id"]], env=env, capture_output=True)
    assert result.returncode == 73
    reopened = Store(store.path)
    assert reopened.get_refactor_run("alpha", run["run_id"])["budget"]["model_calls"]["used"] == 1
    with pytest.raises(Conflict):
        reopened.reserve_operation("alpha", run["run_id"], "draft:1", "input-A")
    with pytest.raises(Conflict):
        reopened.reserve_operation("alpha", run["run_id"], "draft:1", "different-input")
    reopened.reserve_operation("alpha", run["run_id"], "draft:2", "input-A")
    reopened.complete_operation("alpha", run["run_id"], "draft:2", {"actions": []})
    assert Store(store.path).reserve_operation("alpha", run["run_id"], "draft:2", "input-A")["result"] == {"actions": []}
    with pytest.raises(Forbidden):
        reopened.reserve_operation("alpha", run["run_id"], "draft:3", "input-A")
    assert reopened.get_refactor_run("alpha", run["run_id"])["budget"]["model_calls"]["used"] == 2


def test_scan_window_parsed_empty_success_and_replay(store):
    """AT-007 L3: only a parsed empty result counts as successful extraction; persisted results cannot be replaced."""
    _, run, _ = prepared(store, "FX08")
    plan = [{"window_id": "w1", "core_start": 0, "core_end": 100}, {"window_id": "w2", "core_start": 100, "core_end": 200}]
    store.plan_scan_windows("alpha", run["run_id"], plan)
    with pytest.raises(ValueError):
        store.save_scan_window("alpha", run["run_id"], "w1", "extracted")
    store.save_scan_window("alpha", run["run_id"], "w1", "extracted", result={"actions": []})
    store.save_scan_window("alpha", run["run_id"], "w2", "failed", error={"code": "timeout"})
    windows = Store(store.path).plan_scan_windows("alpha", run["run_id"], plan)
    assert [window["status"] for window in windows] == ["extracted", "failed"]
    with pytest.raises(Conflict):
        store.save_scan_window("alpha", run["run_id"], "w1", "failed", error={"code": "unexpected"})


def test_refactor_path_cannot_fall_back_to_legacy_approval(store):
    """AT-024 AT-029 L3: missing registry and forged provenance fail closed; new runs cannot use legacy proposal writes."""
    _, run, units = prepared(store)
    proposed = basic_action(units)
    with pytest.raises(Conflict):
        store.save_proposal("alpha", run["run_id"], [proposed])
    proposed["owner"] = "原文没有这个人"
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("alpha", run["run_id"], [proposed])
    proposed = basic_action(units)
    proposed["citations"][0]["workspace_id"] = "other"
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("alpha", run["run_id"], [proposed])
    proposed = basic_action(units)
    proposed["field_support"]["owner"] = {"origin": "human_override", "support": "supported", "supporting_evidence_ids": [], "human_change_event_id": "forged"}
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("alpha", run["run_id"], [proposed])
    assert store.get_proposal("alpha", run["run_id"]) is None
    assert store.list_tasks("alpha") == []


def test_partial_execution_rolls_back_tasks_links_and_receipt(store):
    """AT-041 L3: an insert failure rolls back task rows, source uniqueness records, execution receipt, and execution event."""
    _, run, units = prepared(store, "FX07")
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [action(units, "整理测试记录", "小林"), action(units, "更新操作指南", "小林")])
    approve(store, run["run_id"], proposal)
    with sqlite3.connect(store.path) as connection:
        connection.execute("CREATE TRIGGER fail_second BEFORE INSERT ON tasks WHEN NEW.action_index=1 BEGIN SELECT RAISE(ABORT, 'test fault'); END")
    with pytest.raises(sqlite3.IntegrityError):
        execute(store, run["run_id"], proposal)
    assert store.list_tasks("alpha") == []
    assert store.get_proposal("alpha", run["run_id"])["status"] == "approved"
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM source_task_links").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM task_metadata").fetchone()[0] == 0
        connection.execute("DROP TRIGGER fail_second")
    assert len(execute(store, run["run_id"], proposal)) == 2


def test_cancel_execution_race_commits_only_one_legal_transition(store):
    """AT-031 L3: cancellation racing execution produces either a cancelled family with zero tasks or a committed execution."""
    _, run, units = prepared(store)
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
    approve(store, run["run_id"], proposal)
    barrier = Barrier(2)

    def race(operation):
        barrier.wait()
        try:
            if operation == "cancel":
                store.cancel_proposal("alpha", run["run_id"], base_revision=1,
                    base_hash=proposal["proposal_hash"], reason="会后取消", actor_id="service:alpha")
            else:
                execute(store, run["run_id"], proposal)
            return operation
        except (Conflict, Forbidden):
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(race, ["cancel", "execute"]))
    assert outcomes.count("conflict") == 1
    current = store.get_proposal("alpha", run["run_id"])
    tasks = store.list_tasks("alpha")
    assert (current["status"], len(tasks)) in {("cancelled", 0), ("executed", 1)}


def test_cross_run_concurrent_execution_has_database_source_uniqueness(store):
    """AT-035 L3: concurrent different runs sharing an exact source commit one task and one source link."""
    meeting, first_run, first_units = prepared(store)
    _, second_run, second_units = prepared(store, existing_meeting=meeting)
    pairs = []
    for run, units in ((first_run, first_units), (second_run, second_units)):
        proposal = store.save_versioned_proposal("alpha", run["run_id"], [basic_action(units)])
        approve(store, run["run_id"], proposal)
        pairs.append((run, proposal))
    barrier = Barrier(2)

    def finish(pair):
        barrier.wait()
        return execute(store, pair[0]["run_id"], pair[1])[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(finish, pairs))
    assert len({result["task_id"] for result in results}) == 1
    assert sum(result["already_created"] for result in results) == 1
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM source_task_links").fetchone()[0] == 1


def test_atomic_refactor_intent_closes_initialization_crash_gap(store):
    """AT-044 L3: an uninitialized new-version intent is durable and cannot use legacy effect methods after restart."""
    meeting = store.create_meeting("alpha", MeetingInput(title="新流程", transcript=FIXTURES["FX05"]["source_text"]))
    run = store.create_run("alpha", RunRequest(meeting_id=meeting["meeting_id"], question="整理任务", mode="actions"), refactor_intent=True)[0]
    reopened = Store(store.path)
    assert reopened.get_run("alpha", run["run_id"])["refactor_intent"] is True
    assert reopened.get_refactor_run("alpha", run["run_id"]) is None
    chunk = reopened.get_chunks("alpha", meeting["meeting_id"])[0]
    with pytest.raises(Conflict) as caught:
        reopened.save_proposal("alpha", run["run_id"], [{"title": "提交测试报告", "owner": "小王", "citations": [{"chunk_id": chunk.chunk_id, "quote": chunk.text}]}])
    assert caught.value.code == "versioned_path_required"
    assert reopened.list_tasks("alpha") == []


def test_model_attempt_reserves_all_budget_dimensions_atomically(store):
    """AT-013 AT-014 L3: any failed dimension rolls back one attempt, while committed call/input/output/time bounds survive restart and replay."""
    meeting = store.create_meeting("alpha", MeetingInput(title="预算", transcript="小王：提交测试报告。"))
    run = store.create_run("alpha", RunRequest(meeting_id=meeting["meeting_id"], question="整理行动", mode="actions"))[0]
    limits = {"model_calls": 2, "input_chars": 100, "output_chars": 80, "processing_seconds": 20}
    store.initialize_refactor_run("alpha", run["run_id"], {}, limits)
    with pytest.raises(Forbidden):
        store.reserve_model_attempt("alpha", run["run_id"], "draft:failed", input_chars=30, output_chars=90, processing_seconds=5)
    empty = store.get_refactor_run("alpha", run["run_id"])
    assert all(budget["used"] == 0 for budget in empty["budget"].values())
    assert empty["operations"] == []
    original = store.reserve_model_attempt("alpha", run["run_id"], "draft:1", input_chars=30, output_chars=40, processing_seconds=5)
    assert original == {"model_calls": 1, "input_chars": 30, "output_chars": 40, "processing_seconds": 5}
    reopened = Store(store.path)
    assert reopened.reserve_model_attempt("alpha", run["run_id"], "draft:1", input_chars=30, output_chars=40, processing_seconds=5) == original
    with pytest.raises(Conflict):
        reopened.reserve_model_attempt("alpha", run["run_id"], "draft:1", input_chars=31, output_chars=40, processing_seconds=5)
    assert {key: value["used"] for key, value in reopened.get_refactor_run("alpha", run["run_id"])["budget"].items()} == original


def test_persisted_snapshot_hash_is_rechecked_before_effects(store):
    """AT-032 L3: changing stored selection without its canonical hash cannot expand an approved effect snapshot."""
    _, run, units = prepared(store, "FX07")
    proposal = store.save_versioned_proposal("alpha", run["run_id"], [action(units, "整理测试记录", "小林"), action(units, "更新操作指南", "小林")], selected_item_ids=["item_1"])
    approve(store, run["run_id"], proposal)
    with sqlite3.connect(store.path) as connection:
        row = connection.execute("SELECT snapshot FROM proposal_revisions WHERE run_id=?", (run["run_id"],)).fetchone()
        snapshot = json.loads(row[0])
        snapshot["selected_item_ids"] = ["item_1", "item_2"]
        connection.execute("UPDATE proposal_revisions SET snapshot=? WHERE run_id=?", (json.dumps(snapshot), run["run_id"]))
    with pytest.raises(Conflict) as caught:
        execute(store, run["run_id"], proposal)
    assert caught.value.code == "proposal_integrity_conflict"
    assert store.list_tasks("alpha") == []


def test_human_distinct_confirmation_requires_new_revision_and_approval(store):
    """AT-037 L3: an unresolved identity creates nothing until an authenticated distinct-task edit and new exact approval; manual identity never masquerades as a source fact."""
    meeting, blocked_run, blocked_units = prepared(store)
    unresolved_action = basic_action(blocked_units)
    unresolved_action.update(title="测试报告提交", source_action_quote=None)
    blocked = store.save_versioned_proposal("alpha", blocked_run["run_id"], [unresolved_action])
    approve(store, blocked_run["run_id"], blocked)
    assert execute(store, blocked_run["run_id"], blocked)[0]["status"] == "possible_duplicate"
    assert store.list_tasks("alpha") == []

    _, run, units = prepared(store, existing_meeting=meeting)
    candidate = basic_action(units)
    candidate.update(title="测试报告提交", source_action_quote=None)
    pending = store.save_versioned_proposal("alpha", run["run_id"], [candidate])
    assert pending["source_relations"]["item_1"]["status"] == "possible_duplicate"
    revised = edit(store, run["run_id"], pending, {"item_1": {"duplicate_resolution": "confirmed_distinct"}})
    assert revised["proposal_hash"] != pending["proposal_hash"] and revised["revision"] == 2
    assert revised["actions"][0]["source_action_quote"] is None
    relation = revised["source_relations"]["item_1"]
    assert relation["status"] == "new" and relation["source_action_id"] is None
    assert relation["identity_origin"] == "human_declared_distinct"
    assert relation["human_action_id"].startswith("ha_")
    change = revised["human_changes"][0]
    assert change["event_id"] == relation["identity_confirmation_event_id"]
    assert change["actor_id"] == "service:alpha" and change["reason"]
    assert change["changes"][0]["field"] == "duplicate_resolution"
    with pytest.raises(Conflict):
        approve(store, run["run_id"], pending)
    with pytest.raises(Forbidden):
        execute(store, run["run_id"], revised)
    approve(store, run["run_id"], revised)
    task = execute(store, run["run_id"], revised)[0]
    assert task["source_action_id"] is None and task["human_action_id"] == relation["human_action_id"]
    assert task["identity_origin"] == "human_declared_distinct"
    assert task["identity_confirmation_event_id"] == change["event_id"]
    assert task["field_support"]["duplicate_resolution"]["supporting_evidence_ids"] == []
    assert Store(store.path).execute_proposal("alpha", run["run_id"], revised["proposal_hash"], actor_id="service:alpha", revision=2) == [task]
    assert len(store.list_tasks("alpha")) == 1

    # The next extraction inherits neither this human authority nor its identity.
    _, later_run, later_units = prepared(store, existing_meeting=meeting)
    later_action = basic_action(later_units)
    later_action.update(title="测试报告提交", source_action_quote=None)
    later = store.save_versioned_proposal("alpha", later_run["run_id"], [later_action])
    assert later["source_relations"]["item_1"]["status"] == "possible_duplicate"
    approve(store, later_run["run_id"], later)
    assert execute(store, later_run["run_id"], later)[0]["task_id"] is None
    assert len(store.list_tasks("alpha")) == 1
    # A later literal anchor in overlapping source still cannot promote the
    # human-created identity into a proven meeting identity behind the scenes.
    _, exact_run, exact_units = prepared(store, existing_meeting=meeting)
    exact = store.save_versioned_proposal("alpha", exact_run["run_id"], [basic_action(exact_units)])
    relation = exact["source_relations"]["item_1"]
    assert relation["status"] == "possible_duplicate" and relation["candidate_task_id"] == task["task_id"]
    approve(store, exact_run["run_id"], exact)
    assert execute(store, exact_run["run_id"], exact)[0]["task_id"] is None
    assert len(store.list_tasks("alpha")) == 1


def test_human_distinct_declaration_cannot_override_exact_existing_task(store):
    """AT-035 AT-037 AT-038 L3: a distinct-task declaration cannot bypass a proven exact-source link or mutate its old task."""
    meeting, first_run, units = prepared(store)
    first = store.save_versioned_proposal("alpha", first_run["run_id"], [basic_action(units)])
    approve(store, first_run["run_id"], first)
    task = execute(store, first_run["run_id"], first)[0]
    _, second_run, second_units = prepared(store, existing_meeting=meeting)
    second = store.save_versioned_proposal("alpha", second_run["run_id"], [basic_action(second_units)])
    revised = edit(store, second_run["run_id"], second, {"item_1": {"duplicate_resolution": "confirmed_distinct", "owner": "小李"}})
    assert revised["source_relations"]["item_1"]["status"] == "already_created"
    assert revised["source_relations"]["item_1"]["task_id"] == task["task_id"]
    assert "human_action_id" not in revised["source_relations"]["item_1"]
    approve(store, second_run["run_id"], revised)
    result = execute(store, second_run["run_id"], revised)[0]
    assert result["task_id"] == task["task_id"] and result["already_created"]
    assert result["owner"] == "小王" and result["source_action_id"].startswith("sa_")
    assert len(store.list_tasks("alpha")) == 1


def test_model_or_forged_human_cannot_declare_distinct_identity(store):
    """AT-037 L3: neither a model declaration nor a forged human event can grant permission to create an unresolved identity."""
    _, run, units = prepared(store)
    candidate = basic_action(units)
    candidate.update(title="测试报告提交", source_action_quote=None, duplicate_resolution="confirmed_distinct")
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("alpha", run["run_id"], [candidate])
    candidate["field_support"]["duplicate_resolution"] = {"origin": "human_override", "support": "supported", "supporting_evidence_ids": [], "human_change_event_id": "hc_forged"}
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("alpha", run["run_id"], [candidate])
    assert store.get_proposal("alpha", run["run_id"]) is None
    assert store.list_tasks("alpha") == []
