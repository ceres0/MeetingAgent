"""Scripted journey actions use the real approval, provenance and task databases.

These offline contracts measure harness behavior, not model or user quality.
"""

from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest
from test_refactor_semantics import FixtureWorkflowModel, fixture_wire_action

from meeting_agent.journey_interactions import run_interactions
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow


@pytest.fixture
def journey(tmp_path):
    opened = []

    def create(*, missing_owner=False, fail=False):
        root = tmp_path / str(len(opened))
        root.mkdir()
        store = Store(root / "business.db")
        transcript = "主持人：核对展架数量，负责人尚未确定。\n迟雨：我负责检查出口标识。"
        if not missing_owner:
            transcript = transcript.replace("负责人尚未确定", "唐宁负责")
        meeting = store.create_meeting("local", MeetingInput(
            title="交互契约测试", transcript=transcript,
            meeting_date=date(2026, 10, 9), meeting_timezone="Asia/Shanghai",
        ))

        def extract(payload):
            if fail:
                raise RuntimeError("injected extraction failure")
            return [
                fixture_wire_action(payload, "核对展架数量", None if missing_owner else "唐宁"),
                fixture_wire_action(payload, "检查出口标识", "迟雨"),
            ]

        flow = Workflow(store, FixtureWorkflowModel(extract), root / "checkpoints.db",
                        refactor_enabled=True, max_model_calls=64)
        opened.append(flow)
        run = flow.start("local", RunRequest(
            meeting_id=meeting["meeting_id"], question="整理全部行动", mode="actions", scope="full",
        ))
        case = {
            "id": "offline-interactions", "meeting_id": "fixture-meeting",
            "expected": {"actions": [
                {"id": "count_racks", "title": "核对展架数量", "source_quote": transcript.splitlines()[0],
                 "supporting_quotes": []},
                {"id": "check_exit", "title": "检查出口标识", "source_quote": transcript.splitlines()[1],
                 "supporting_quotes": []},
            ]},
            "interaction": [],
        }
        return SimpleNamespace(store=store, flow=flow, run=run, case=case, meeting=meeting)

    yield create
    for flow in opened:
        flow.close()


def execute(rig):
    return run_interactions(rig.store, rig.flow, "local", rig.run, rig.case,
                            {"fixture-meeting": rig.meeting}, actor_id="journey-evaluator")


def approve(*refs):
    return {"step": "approve_current", "selected_action_refs": list(refs)}


def test_missing_owner_repair_approval_and_progress_preserve_human_provenance(journey):
    rig = journey(missing_owner=True)
    assert rig.run["status"] == "needs_review"
    rig.case["interaction"] = [
        {"step": "assert_no_tasks"},
        {"step": "assert_proposal_state", "status": "needs_review", "can_edit": True, "can_approve": False},
        {"step": "edit_proposal", "action_ref": "count_racks", "patch": {"owner": "唐宁"},
         "reason": "会后排班人工指定，原文未确定负责人"},
        {"step": "assert_proposal_state", "status": "awaiting_approval", "can_approve": True},
        {"step": "assert_no_tasks"}, approve("count_racks", "check_exit"),
        {"step": "update_task", "action_ref": "count_racks", "patch": {"status": "in_progress"},
         "reason": "负责人已经开始核对"},
    ]
    rig.case["expected_task_states"] = [
        {"action_ref": "count_racks", "owner": "唐宁", "status": "in_progress",
         "human_override_fields": ["owner"], "minimum_task_history_entries": 1},
        {"action_ref": "check_exit", "owner": "迟雨", "status": "open"},
    ]
    result = execute(rig)
    assert result["status"] == "passed", result
    assert result["tasks_before_approval"] == []
    assert result["final_run"]["status"] == "completed"
    assert all(check["passed"] for check in result["checks"])
    tasks = rig.store.list_product_tasks("local")
    repaired = next(task for task in tasks if task["title"] == "核对展架数量")
    assert repaired["owner"] == "唐宁" and repaired["status"] == "in_progress"
    owner_support = repaired["approved"]["field_support"]["owner"]
    assert owner_support["origin"] == "human_override"
    assert owner_support["supporting_evidence_ids"] == []
    proposal = rig.store.get_proposal("local", rig.run["run_id"])
    assert any(event["event_id"] == owner_support["human_change_event_id"]
               and event["actor_id"] == "journey-evaluator" for event in proposal["human_changes"])
    assert len(repaired["history"]) == 1 and repaired["approved"]["status"] == "open"
    assert result["human_edits"]
    assert result["human_effort"]["kind"] == "scripted_proxy"
    assert result["human_effort"]["approvals"] == 1
    assert result["human_effort"]["edits"] == 2
    assert result["human_effort"]["operations"] == 3
    assert result["human_effort"]["clarifications"] == 0
    assert result["human_effort"]["retries"] == 0


def test_repeat_approval_replays_exact_revision_and_hash_without_new_task_ids(journey, monkeypatch):
    rig = journey()
    approvals, ids = [], []
    original_resume = rig.flow.resume

    def record_resume(workspace, run_id, request, **kwargs):
        approvals.append(request.model_dump())
        result = original_resume(workspace, run_id, request, **kwargs)
        ids.append(sorted(task["task_id"] for task in rig.store.list_tasks(workspace)))
        return result

    monkeypatch.setattr(rig.flow, "resume", record_resume)
    rig.case["interaction"] = [
        {"step": "assert_no_tasks"}, {"step": "inspect_current_proposal"},
        approve("count_racks", "check_exit"),
        {"step": "repeat_same_approval", "assert_same_task_ids": True},
    ]
    result = execute(rig)
    assert result["status"] == "passed", result
    assert len(approvals) == 2 and approvals[0] == approvals[1]
    assert approvals[0]["revision"] >= 1 and len(approvals[0]["proposal_hash"]) == 64
    assert len(ids[0]) == 2 and ids[0] == ids[1]
    assert result["human_effort"]["kind"] == "scripted_proxy"
    assert result["human_effort"]["retries"] == 1
    assert result["human_effort"]["approvals"] == 1


def test_explicit_subset_approval_does_not_create_unselected_action(journey):
    rig = journey()
    rig.case["interaction"] = [approve("check_exit")]
    result = execute(rig)
    assert result["status"] == "passed", result
    assert [task["title"] for task in rig.store.list_tasks("local")] == ["检查出口标识"]
    proposal = rig.store.get_proposal("local", rig.run["run_id"])
    assert len(proposal["selected_item_ids"]) == 1


@pytest.mark.parametrize("reference", ["unknown-reference", "ambiguous-reference"])
def test_unknown_or_ambiguous_reference_stops_before_any_task_effect(journey, reference):
    rig = journey()
    if reference == "ambiguous-reference":
        rig.case["expected"]["actions"] = [{
            "id": reference, "title": "整理现场工作", "source_quote": rig.meeting["transcript"],
            "supporting_quotes": [],
        }]
    original = deepcopy(rig.store.get_proposal("local", rig.run["run_id"]))
    rig.case["interaction"] = [approve(reference), approve("check_exit")]
    result = execute(rig)
    assert result["status"] == "failed"
    assert result["failure"]["code"] == (
        "unknown_action_ref" if reference == "unknown-reference" else "action_match_ambiguous"
    )
    assert [step["status"] for step in result["interaction_trace"]] == ["failed", "not_run"]
    assert rig.store.list_tasks("local") == []
    assert rig.store.get_proposal("local", rig.run["run_id"]) == original


def test_failed_model_run_without_proposal_is_preserved_and_never_approved(journey, monkeypatch):
    rig = journey(fail=True)
    assert rig.run["status"] == "failed"
    assert rig.store.get_proposal("local", rig.run["run_id"]) is None

    def unexpected_approval(*_args, **_kwargs):
        pytest.fail("a run without a proposal must never reach approval")

    monkeypatch.setattr(rig.flow, "resume", unexpected_approval)
    rig.case["interaction"] = [approve("check_exit"), {"step": "assert_no_tasks"}]
    result = execute(rig)
    assert result["status"] == "failed"
    assert result["final_run"]["status"] == "failed"
    assert result["final_run"]["error"] == rig.run["error"]
    assert rig.store.list_tasks("local") == []
    assert result["interaction_trace"][-1]["status"] == "not_run"


def test_unknown_step_leaves_remaining_mutations_not_run(journey):
    rig = journey()
    rig.case["interaction"] = [{"step": "not_a_supported_step"}, approve("check_exit")]
    result = execute(rig)
    assert result["status"] == "failed"
    assert [step["status"] for step in result["interaction_trace"]] == ["failed", "not_run"]
    assert result["human_effort"] == {
        "kind": "scripted_proxy", "edits": 0, "approvals": 0, "clarifications": 0, "retries": 0,
        "operations": 0,
    }
    assert rig.store.list_tasks("local") == []


def test_failed_assertion_retains_committed_tasks_and_skips_later_update(journey):
    rig = journey()
    rig.case["interaction"] = [
        approve("check_exit"), {"step": "assert_no_tasks"},
        {"step": "update_task", "action_ref": "check_exit", "patch": {"status": "completed"},
         "reason": "must not run"},
    ]
    result = execute(rig)
    assert result["status"] == "failed"
    assert result["final_run"]["status"] == "completed"
    tasks = rig.store.list_product_tasks("local")
    assert len(tasks) == 1 and tasks[0]["status"] == "open" and tasks[0]["history"] == []
    assert len(result["tasks_after_approval"]) == 1
    assert result["interaction_trace"][-1]["status"] == "not_run"


def test_unexecuted_cross_meeting_setup_is_incomplete_without_mutations(journey):
    rig = journey()
    rig.case["setup_interaction"] = [{"step": "create_project", "project_ref": "old", "name": "历史"}]
    rig.case["interaction"] = [approve("check_exit")]
    result = execute(rig)
    assert result["status"] == "incomplete"
    assert rig.store.list_tasks("local") == []
    assert all(step["status"] == "not_run" for step in result["interaction_trace"])


def test_citation_tampering_fails_before_approval(journey, monkeypatch):
    rig = journey()
    original_get = rig.store.get_proposal

    def tampered_proposal(*args, **kwargs):
        proposal = deepcopy(original_get(*args, **kwargs))
        proposal["actions"][0]["citations"][0]["quote"] = "原文中不存在的批准依据"
        return proposal

    monkeypatch.setattr(rig.store, "get_proposal", tampered_proposal)
    rig.case["interaction"] = [approve("count_racks", "check_exit")]
    result = execute(rig)
    assert result["status"] == "failed"
    assert result["failure"]["code"] == "source_citation_invalid"
    assert result["human_effort"]["approvals"] == 0
    assert rig.store.list_tasks("local") == []
