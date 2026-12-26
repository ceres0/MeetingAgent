"""Product workflow acceptance checks against the real, persistent SQLite store."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from uuid import uuid4

import pytest

from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "product.sqlite")


def meeting_with_tasks(store, *, workspace="alpha", title="研发例会", due_date="2026-10-07"):
    meeting = store.create_meeting(workspace, MeetingInput(
        title=title, meeting_date=date(2026, 10, 8),
        transcript="小王：我负责整理接口。\n小李：我负责更新文档。",
    ))
    run, _ = store.create_run(workspace, RunRequest(
        meeting_id=meeting["meeting_id"], question="整理会议行动", mode="actions",
        idempotency_key=uuid4().hex,
    ))
    proposal = store.save_proposal(workspace, run["run_id"], [
        {"title": "整理接口", "owner": "小王", "due_date": due_date,
         "citations": [{"chunk_id": "fixture-1", "quote": "小王：我负责整理接口。"}]},
        {"title": "更新文档", "owner": "小李", "due_date": None,
         "citations": [{"chunk_id": "fixture-2", "quote": "小李：我负责更新文档。"}]},
    ])
    store.decide_proposal(workspace, run["run_id"], proposal["proposal_hash"], "approve")
    tasks = store.execute_proposal(workspace, run["run_id"], proposal["proposal_hash"])
    return meeting, run, tasks


def attached_tasks(store, *, workspace="alpha", project_name="接口改造", **kwargs):
    project = store.create_project(workspace, project_name, "连续例会的行动跟进")
    meeting, run, tasks = meeting_with_tasks(store, workspace=workspace, **kwargs)
    store.attach_meeting(workspace, project["project_id"], meeting["meeting_id"])
    return project, meeting, run, tasks


def progress(store, task, patch, *, reason="例会后人工更新", key=None, workspace="alpha"):
    return store.update_task_progress(
        workspace, task["task_id"], base_version=task.get("version", 1), patch=patch,
        reason=reason, actor_id="member:wang", idempotency_key=key,
    )


def legacy_condition_task(store):
    """An existing execution can carry an unmet prerequisite in task_metadata."""
    _, _, tasks = meeting_with_tasks(store)
    task_id = tasks[0]["task_id"]
    with store._connection(write=True) as connection:
        connection.execute("UPDATE tasks SET status='blocked_condition' WHERE task_id=?", (task_id,))
        connection.execute("INSERT INTO task_metadata VALUES(?,?)", (task_id, json.dumps({
            "condition": "预算批准", "condition_status": "unmet",
        })))
    return store.get_product_task("alpha", task_id)


def test_projects_members_and_meeting_attachment_survive_restart(store):
    project, meeting, _, _ = attached_tasks(store)
    first = store.add_project_member(
        "alpha", project["project_id"], "小王", email="wang@example.test", feishu_open_id="ou_wang",
    )
    second = store.add_project_member("alpha", project["project_id"], "小李")
    assert first["member_id"] != second["member_id"]
    assert first["feishu_open_id"] == "ou_wang"
    assert second.get("feishu_open_id") is None
    # Repeating the same attachment must not duplicate the meeting.
    store.attach_meeting("alpha", project["project_id"], meeting["meeting_id"])
    reopened = Store(store.path)
    loaded = reopened.get_project("alpha", project["project_id"])
    assert loaded["name"] == project["name"]
    assert {member["member_id"] for member in loaded["members"]} == {
        first["member_id"], second["member_id"],
    }
    assert [item["meeting_id"] for item in loaded["meetings"]] == [meeting["meeting_id"]]
    assert [item["project_id"] for item in reopened.list_projects("alpha")] == [project["project_id"]]


def test_meeting_cannot_silently_move_between_projects(store):
    project, meeting, _, _ = attached_tasks(store)
    other = store.create_project("alpha", "另一个项目")
    with pytest.raises(Conflict):
        store.attach_meeting("alpha", other["project_id"], meeting["meeting_id"])
    assert len(store.get_project("alpha", project["project_id"])["meetings"]) == 1
    assert store.get_project("alpha", other["project_id"])["meetings"] == []


def test_member_mapping_can_be_added_updated_and_cleared_without_editing_tasks(store):
    project, _, _, tasks = attached_tasks(store)
    member = store.add_project_member("alpha", project["project_id"], "小王")
    original = store.get_product_task("alpha", tasks[0]["task_id"])
    updated = store.update_project_member("alpha", project["project_id"], member["member_id"], {
        "email": "wang@example.test", "feishu_open_id": "ou_wang",
    })
    assert updated["member_id"] == member["member_id"]
    assert updated["name"] == "小王" and updated["feishu_open_id"] == "ou_wang"
    renamed = store.update_project_member("alpha", project["project_id"], member["member_id"], {
        "name": "王同学", "email": None, "feishu_open_id": None,
    })
    assert renamed["name"] == "王同学" and renamed["email"] is None
    assert renamed["feishu_open_id"] is None
    assert Store(store.path).get_project("alpha", project["project_id"])["members"] == [renamed]
    assert store.get_product_task("alpha", original["task_id"]) == original


def test_member_update_is_scoped_and_prevents_ambiguous_owner_names(store):
    project = store.create_project("alpha", "项目")
    member = store.add_project_member("alpha", project["project_id"], "小王")
    store.add_project_member("alpha", project["project_id"], "小李")
    other = store.create_project("alpha", "另一个项目")
    beta = store.create_project("beta", "另一个工作区")
    with pytest.raises(Conflict):
        store.add_project_member("alpha", project["project_id"], "小王")
    with pytest.raises(Conflict):
        store.update_project_member("alpha", project["project_id"], member["member_id"], {"name": "小李"})
    for workspace, project_id in (("alpha", other["project_id"]), ("beta", beta["project_id"]),
                                  ("beta", project["project_id"])):
        with pytest.raises(NotFound):
            store.update_project_member(workspace, project_id, member["member_id"], {"feishu_open_id": "ou_unsafe"})
    for patch in ({}, {"name": " "}, {"unknown": "field"}, {"feishu_open_id": []}):
        with pytest.raises(ValueError):
            store.update_project_member("alpha", project["project_id"], member["member_id"], patch)
    assert store.get_project("alpha", project["project_id"])["members"][0] == member


def test_product_resources_are_workspace_scoped(store):
    project, meeting, _, tasks = attached_tasks(store)
    beta_project = store.create_project("beta", "独立工作区")
    task_id = tasks[0]["task_id"]
    operations = [
        lambda: store.get_project("beta", project["project_id"]),
        lambda: store.add_project_member("beta", project["project_id"], "伪造成员"),
        lambda: store.attach_meeting("beta", project["project_id"], meeting["meeting_id"]),
        lambda: store.attach_meeting("beta", beta_project["project_id"], meeting["meeting_id"]),
        lambda: store.get_product_task("beta", task_id),
        lambda: store.update_task_progress("beta", task_id, base_version=1,
                                          patch={"status": "completed"}, reason="越界写入"),
        lambda: store.project_agenda("beta", project["project_id"]),
        lambda: store.record_decision("beta", project["project_id"], meeting["meeting_id"],
                                     "越界决定", "不得写入"),
        lambda: store.link_project_tasks("beta", project["project_id"], task_id,
                                        tasks[1]["task_id"], "followup", "越界关联"),
    ]
    for operation in operations:
        with pytest.raises(NotFound):
            operation()
    assert store.list_product_tasks("beta") == []
    assert store.get_product_task("alpha", task_id)["version"] == 1


def test_task_filters_intersect_project_and_meeting_scope(store):
    project, meeting, _, tasks = attached_tasks(store)
    other_project, other_meeting, _, other_tasks = attached_tasks(store, project_name="独立项目")
    _, _, unassigned = meeting_with_tasks(store, title="未归档会议")
    store.create_project("beta", "隔离项目")
    assert {task["task_id"] for task in store.list_product_tasks("alpha")} == {
        task["task_id"] for task in tasks + other_tasks + unassigned
    }
    assert {task["task_id"] for task in store.list_product_tasks(
        "alpha", project_id=project["project_id"], meeting_id=meeting["meeting_id"],
    )} == {task["task_id"] for task in tasks}
    assert store.list_product_tasks(
        "alpha", project_id=other_project["project_id"], meeting_id=meeting["meeting_id"],
    ) == []
    assert {task["task_id"] for task in store.list_product_tasks(
        "alpha", meeting_id=other_meeting["meeting_id"],
    )} == {task["task_id"] for task in other_tasks}


def test_progress_overlay_preserves_approved_proposal_and_execution_snapshot(store):
    _, run, tasks = meeting_with_tasks(store)
    original = store.get_product_task("alpha", tasks[0]["task_id"])
    proposal = store.get_proposal("alpha", run["run_id"])
    with store._connection() as connection:
        before_row = dict(connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (original["task_id"],),
        ).fetchone())
    assert original["version"] == 1
    assert original["status"] == "open"
    assert original["history"] == []
    updated = progress(store, original, {
        "title": "整理并发布接口说明", "owner": "小李", "due_date": "2026-10-12",
        "status": "in_progress",
    }, key="progress-1")
    assert updated["version"] == 2 and updated["status"] == "in_progress"
    assert updated["owner"] == "小李" and updated["title"] == "整理并发布接口说明"
    assert updated["approved"] == original["approved"]
    assert updated["approved"]["title"] == "整理接口"
    assert len(updated["history"]) == 1
    assert updated["history"][0]["actor_id"] == "member:wang"
    assert updated["history"][0]["reason"] == "例会后人工更新"
    assert updated["history"][0]["before"]["owner"] == "小王"
    assert updated["history"][0]["after"]["owner"] == "小李"
    reopened = Store(store.path)
    assert reopened.get_product_task("alpha", original["task_id"]) == updated
    assert reopened.get_proposal("alpha", run["run_id"]) == proposal
    assert reopened.execute_proposal("alpha", run["run_id"], proposal["proposal_hash"]) == tasks
    with reopened._connection() as connection:
        assert dict(connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (original["task_id"],),
        ).fetchone()) == before_row


@pytest.mark.parametrize("status", ["open", "in_progress", "blocked", "completed", "cancelled"])
def test_all_documented_task_statuses_are_persistent(store, status):
    _, _, tasks = meeting_with_tasks(store)
    updated = progress(store, tasks[0], {
        "status": status, **({"blocked_reason": "等待测试环境"} if status == "blocked" else {}),
    })
    assert updated["status"] == status
    assert Store(store.path).get_product_task("alpha", tasks[0]["task_id"])["status"] == status


def test_stale_progress_is_rejected_and_exact_idempotency_replay_is_durable(store):
    _, _, tasks = meeting_with_tasks(store)
    first = progress(store, tasks[0], {"status": "in_progress"}, key="transition-1")
    latest = progress(store, first, {"status": "completed"}, key="transition-2")
    reopened = Store(store.path)
    assert progress(reopened, tasks[0], {"status": "in_progress"}, key="transition-1") == first
    with pytest.raises(Conflict) as stale:
        progress(reopened, tasks[0], {"status": "cancelled"}, key="late-update")
    assert stale.value.code == "stale_task_version"
    with pytest.raises(Conflict):
        progress(reopened, tasks[0], {"status": "cancelled"}, key="transition-1")
    assert reopened.get_product_task("alpha", tasks[0]["task_id"]) == latest
    assert len(latest["history"]) == 2


def test_concurrent_progress_writers_have_one_winner(store):
    _, _, tasks = meeting_with_tasks(store)
    barrier = Barrier(2)

    def change(status):
        barrier.wait()
        try:
            return progress(store, tasks[0], {"status": status}, key=status)
        except Conflict as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, ["in_progress", "completed"]))
    assert sum(isinstance(result, Conflict) for result in results) == 1
    current = store.get_product_task("alpha", tasks[0]["task_id"])
    assert current["version"] == 2 and len(current["history"]) == 1


@pytest.mark.parametrize("patch", [
    {"status": "executed"}, {"due_date": "明天"}, {"owner": " "},
    {"approved": {"status": "completed"}}, {"condition_unresolved": False},
])
def test_invalid_progress_cannot_modify_or_invent_approval_state(store, patch):
    _, _, tasks = meeting_with_tasks(store)
    original = store.get_product_task("alpha", tasks[0]["task_id"])
    with pytest.raises(ValueError):
        progress(store, original, patch)
    assert store.get_product_task("alpha", original["task_id"]) == original


@pytest.mark.parametrize("status", ["open", "in_progress", "completed"])
def test_unmet_condition_cannot_be_bypassed_by_progress_status(store, status):
    original = legacy_condition_task(store)
    assert original["status"] == "blocked" and original["condition_unresolved"] is True
    assert original["approved"]["status"] == "blocked_condition"
    with pytest.raises((Conflict, Forbidden, ValueError)):
        progress(store, original, {"status": status})
    assert store.get_product_task("alpha", original["task_id"]) == original


@pytest.mark.parametrize("resolution", ["fulfilled", "waived_by_human"])
def test_explicit_condition_resolution_requires_reason_and_preserves_source(store, resolution):
    original = legacy_condition_task(store)
    patch = {"status": "in_progress", "condition_resolution": resolution}
    with pytest.raises((Forbidden, ValueError)):
        progress(store, original, patch, reason=" ")
    resolved = progress(store, original, patch, reason="负责人确认预算已经获批", key="resolve-condition")
    assert resolved["condition_unresolved"] is False
    assert resolved["status"] == "in_progress"
    assert resolved["approved"] == original["approved"]
    assert len(resolved["history"]) == 1
    assert progress(store, resolved, {"status": "completed"})["status"] == "completed"


def test_agenda_uses_current_progress_and_explicit_calendar_date(store):
    project, meeting, _, tasks = attached_tasks(store)
    later, _, more = meeting_with_tasks(store, title="下周例会", due_date="2026-10-08")
    store.attach_meeting("alpha", project["project_id"], later["meeting_id"])
    progress(store, tasks[1], {"status": "blocked", "blocked_reason": "等待评审"})
    progress(store, more[0], {"status": "completed"})
    progress(store, more[1], {"status": "cancelled"})
    attached_tasks(store, project_name="不要混入的项目")
    agenda = store.project_agenda("alpha", project["project_id"], today=date(2026, 10, 8))
    assert {item["task_id"] for item in agenda["unfinished_tasks"]} == {
        tasks[0]["task_id"], tasks[1]["task_id"],
    }
    assert {item["task_id"] for item in agenda["blocked_tasks"]} == {tasks[1]["task_id"]}
    assert {item["task_id"] for item in agenda["overdue_tasks"]} == {tasks[0]["task_id"]}
    assert {item["meeting_id"] for item in agenda["recent_meetings"]} == {
        meeting["meeting_id"], later["meeting_id"],
    }
    assert agenda["decision_changes"] == []
    assert store.project_agenda("alpha", project["project_id"], today="2026-10-08") == agenda


@pytest.mark.parametrize("due_date", ["2026-10-08", "2026-10-09", "下周五", None])
def test_agenda_does_not_call_today_future_or_unknown_dates_overdue(store, due_date):
    project, _, _, tasks = attached_tasks(store, due_date=due_date)
    agenda = store.project_agenda("alpha", project["project_id"], today="2026-10-08")
    assert agenda["overdue_tasks"] == []
    assert {item["task_id"] for item in agenda["suggested_topics"] if item["kind"] == "progress_check"} == {
        task["task_id"] for task in tasks
    }


def test_decisions_require_explicit_supersession_in_same_project(store):
    project, meeting, _, _ = attached_tasks(store)
    later, _, _ = meeting_with_tasks(store, title="后续会议")
    store.attach_meeting("alpha", project["project_id"], later["meeting_id"])
    first = store.record_decision("alpha", project["project_id"], meeting["meeting_id"],
                                  "使用方案 A", "已评审", actor_id="member:wang")
    second = store.record_decision("alpha", project["project_id"], later["meeting_id"],
                                   "改用方案 B", "根据新需求调整", actor_id="member:wang",
                                   supersedes_id=first["decision_id"])
    assert first["status"] == "active"
    assert second["supersedes_id"] == first["decision_id"]
    assert second["status"] == "active"
    agenda = store.project_agenda("alpha", project["project_id"])
    assert any(item["decision_id"] == second["decision_id"] for item in agenda["decision_changes"])
    assert {item["decision_id"]: item["status"] for item in agenda["decisions"]} == {
        first["decision_id"]: "superseded", second["decision_id"]: "active",
    }
    replacement = next(event for event in agenda["decision_changes"] if event["decision_id"] == second["decision_id"])
    assert replacement["event"] == "decision_replaced"
    assert replacement["actor_id"] == "member:wang"
    assert replacement["detail"]["supersedes_id"] == first["decision_id"]
    assert replacement["detail"]["origin"] == "human_recorded"
    assert [item["decision_id"] for item in agenda["suggested_topics"] if item["kind"] == "decision_change"] == [second["decision_id"]]
    with pytest.raises(Conflict):
        store.record_decision("alpha", project["project_id"], later["meeting_id"],
                              "再次覆盖旧决定", "必须从当前决定继续", supersedes_id=first["decision_id"])
    other_project, other_meeting, _, _ = attached_tasks(store, project_name="隔离决策")
    with pytest.raises((Conflict, NotFound)):
        store.record_decision("alpha", other_project["project_id"], other_meeting["meeting_id"],
                              "跨项目覆盖", "不得接受", supersedes_id=second["decision_id"])
    with pytest.raises((Conflict, NotFound)):
        store.record_decision("alpha", project["project_id"], other_meeting["meeting_id"],
                              "跨项目会议", "不得接受")


@pytest.mark.parametrize("relation", ["followup", "duplicate"])
def test_task_relationships_preserve_both_tasks_and_require_same_project(store, relation):
    project, _, _, tasks = attached_tasks(store)
    before = [store.get_product_task("alpha", task["task_id"]) for task in tasks]
    linked = store.link_project_tasks(
        "alpha", project["project_id"], tasks[0]["task_id"], tasks[1]["task_id"],
        relation, "人工核对两场讨论后的关系", actor_id="member:wang",
    )
    assert linked["relation"] == relation
    assert [store.get_product_task("alpha", task["task_id"]) for task in tasks] == before
    assert linked in store.project_agenda("alpha", project["project_id"])["task_links"]
    _, _, _, other_tasks = attached_tasks(store, project_name="其他项目")
    with pytest.raises((Conflict, NotFound)):
        store.link_project_tasks("alpha", project["project_id"], tasks[0]["task_id"],
                                 other_tasks[0]["task_id"], relation, "不得关联跨项目任务")
