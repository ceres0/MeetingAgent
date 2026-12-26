"""Product correction acceptance using the actual graph and temporary SQLite.

The scripted model is deliberate test input, not evidence of model accuracy.
"""

from copy import deepcopy

import pytest

from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import (
    ApprovalRequest,
    MeetingInput,
    ProposalCancelRequest,
    ProposalEditRequest,
    RunRequest,
)
from meeting_agent.storage import Conflict, Store
from meeting_agent.workflow import Workflow

SOURCE = "主持人：确认整理测试记录，负责人尚未确定，下周五交付。\n主持人：确认小林更新操作指南。"


class ReviewModel(FakeModel):
    def __init__(self, *, missing_owner=True, title="整理测试记录", anchor="整理测试记录",
                 two_actions=False, drop_candidate=False, bad_source=False, date_support=None):
        self.missing_owner = missing_owner
        self.title, self.anchor = title, anchor
        self.two_actions, self.drop_candidate = two_actions, drop_candidate
        self.bad_source, self.date_support = bad_source, date_support
        self.calls = []

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        if stage in {"extract_window", "draft"}:
            units = payload.get("evidence_units") or build_evidence_units(payload["evidence"], max_unit_chars=400)
            unit = next(unit for unit in units if "整理测试记录" in unit["quote"])
            action = {"item_id": "records", "title": self.title, "source_action_quote": self.anchor,
                      "owner": None if self.missing_owner else "小林", "evidence_ids": [unit["unit_id"]],
                      "field_support": {"title": {"supporting_evidence_ids": [unit["unit_id"]]},
                                        "owner": {"support": "insufficient"}}}
            if not self.missing_owner:
                owner_unit = next(unit for unit in units if "小林" in unit["quote"])
                action["evidence_ids"] = list(dict.fromkeys([unit["unit_id"], owner_unit["unit_id"]]))
                action["field_support"]["owner"] = {"supporting_evidence_ids": [owner_unit["unit_id"]]}
            if self.date_support:
                action.update(due_raw="下周五", due_date="2026-10-16", due_date_derivation="model prose")
                action["field_support"]["due_date"] = {"origin": "meeting_inferred", "support": self.date_support,
                    "supporting_evidence_ids": [unit["unit_id"]], "derivation": "model prose"}
            actions = [action]
            if self.two_actions:
                other = next(unit for unit in units if "更新操作指南" in unit["quote"])
                actions.append({"item_id": "guide", "title": "更新操作指南", "source_action_quote": "更新操作指南",
                    "owner": "小林", "evidence_ids": [other["unit_id"]],
                    "field_support": {field: {"supporting_evidence_ids": [other["unit_id"]]}
                                      for field in ("title", "owner")}})
            result = resolve_model_draft({"actions": actions}, units)
            if self.bad_source:
                result["actions"][0]["citations"][0]["char_start"] += 1
            return result, {"fake": True, "requests": 0}
        if stage == "reconcile_actions" and self.drop_candidate:
            return {"actions": payload["candidates"][:1]}, {"fake": True, "requests": 0}
        return super().complete(stage, payload)


def setup_flow(tmp_path, model=None, *, task_type="full_actions", **options):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="周会", transcript=SOURCE,
        meeting_date="2026-10-08", meeting_timezone="Asia/Shanghai"))
    model = model or ReviewModel()
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite", refactor_enabled=True, **options)
    run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理行动项",
                                         mode="actions", task_type=task_type))
    return store, model, flow, run


def edit_request(proposal, patches, **kwargs):
    return ProposalEditRequest(base_revision=proposal["revision"], base_hash=proposal["proposal_hash"],
        patches=patches, reason="会后由会议负责人核对", **kwargs)


def approval(proposal):
    return ApprovalRequest(proposal_hash=proposal["proposal_hash"], revision=proposal["revision"], decision="approve")


@pytest.mark.parametrize("task_type", ["full_actions", "targeted_actions"])
def test_unknown_owner_human_completes_and_approves_exact_revision_after_restart(tmp_path, task_type):
    store, model, flow, run = setup_flow(tmp_path, task_type=task_type)
    try:
        assert run["status"] == "needs_review", run
        assert run["result"]["can_edit_proposal"] and not run["result"]["can_request_approval"]
        old = run["result"]["current_proposal"]
        assert old["status"] == "needs_review"
        assert old["review_issues"] == [{"item_id": "records", "field": "owner",
                                        "code": "owner_missing_requires_clarification", "blocking": True}]
        assert any(stage == "review_batch" for stage, _ in model.calls)
        assert store.list_tasks("local") == []
        with pytest.raises(Conflict):
            flow.resume("local", run["run_id"], approval(old))
        calls = len(model.calls)
        request = edit_request(old, {"records": {"owner": "会议负责人", "due_date": "2026-10-19", "title": "汇总测试记录并归档"}},
                               idempotency_key="complete-records")
        edited = flow.edit_proposal("local", run["run_id"], request)
        assert edited["status"] == "awaiting_approval" and edited["revision"] == 2
        assert edited["proposal_hash"] != old["proposal_hash"]
        assert flow.edit_proposal("local", run["run_id"], request) == edited
        assert len(model.calls) == calls
        assert flow.get("local", run["run_id"])["status"] == "awaiting_approval"
        before, after = old["actions"][0], edited["actions"][0]
        assert before["citations"] == after["citations"]
        assert before["source_action_quote"] == after["source_action_quote"] == "整理测试记录"
        assert old["source_relations"]["records"]["source_action_id"] == edited["source_relations"]["records"]["source_action_id"]
        for field in ("title", "owner", "due_date"):
            assert after["field_support"][field]["origin"] == "human_override"
            assert after["field_support"][field]["supporting_evidence_ids"] == []
        with pytest.raises(Conflict):
            flow.resume("local", run["run_id"], approval(old))
        flow.close()
        flow = Workflow(store, ReviewModel(), tmp_path / "checkpoints.sqlite", refactor_enabled=True)
        done = flow.resume("local", run["run_id"], approval(edited))
        assert done["status"] == "completed", done
        assert flow.resume("local", run["run_id"], approval(edited))["status"] == "completed"
        tasks = store.list_tasks("local")
        assert len(tasks) == 1
        assert (tasks[0]["title"], tasks[0]["owner"], tasks[0]["due_date"]) == ("汇总测试记录并归档", "会议负责人", "2026-10-19")
        assert tasks[0]["proposal_revision"] == 2
    finally:
        flow.close()


def test_partial_edit_stays_reviewable_and_explicit_selection_can_exclude_unknown_owner(tmp_path):
    store, _, flow, run = setup_flow(tmp_path, ReviewModel(two_actions=True))
    try:
        proposal = run["result"]["current_proposal"]
        revised = flow.edit_proposal("local", run["run_id"], edit_request(proposal, {"records": {"title": "整理本周测试记录"}}))
        assert revised["status"] == "needs_review"
        assert flow.get("local", run["run_id"])["status"] == "needs_review"
        with pytest.raises(Conflict):
            flow.resume("local", run["run_id"], approval(revised))
        selected = flow.edit_proposal("local", run["run_id"], edit_request(revised, {}, selected_item_ids=["guide"]))
        assert selected["status"] == "awaiting_approval"
        assert selected["review_issues"][0]["blocking"] is False
        done = flow.resume("local", run["run_id"], approval(selected))
        assert done["status"] == "completed"
        assert done["result"]["coverage"]["scan_complete"]
        assert [task["title"] for task in store.list_tasks("local")] == ["更新操作指南"]
    finally:
        flow.close()


def test_cancelled_edit_replay_does_not_reopen_or_execute_run(tmp_path):
    store, _, flow, run = setup_flow(tmp_path)
    try:
        proposal = run["result"]["current_proposal"]
        request = edit_request(proposal, {"records": {"owner": "小林"}}, idempotency_key="edit-before-cancel")
        revised = flow.edit_proposal("local", run["run_id"], request)
        flow.cancel("local", run["run_id"], ProposalCancelRequest(base_revision=revised["revision"],
            base_hash=revised["proposal_hash"], reason="本次提案取消"))
        assert flow.edit_proposal("local", run["run_id"], request)["status"] == "cancelled"
        assert flow.get("local", run["run_id"])["status"] == "cancelled"
        assert flow.retry("local", run["run_id"])["status"] == "cancelled"
        assert store.list_tasks("local") == []
    finally:
        flow.close()


@pytest.mark.parametrize("original_title,expected_identity", [("整理测试记录", True), ("测试记录整理", False)])
def test_title_edit_without_explicit_source_anchor_preserves_original_identity(tmp_path, original_title, expected_identity):
    _, _, flow, run = setup_flow(tmp_path, ReviewModel(title=original_title, anchor=None))
    try:
        proposal = run["result"]["current_proposal"]
        old_identity = proposal["source_relations"]["records"]["source_action_id"]
        assert bool(old_identity) is expected_identity
        edited = flow.edit_proposal("local", run["run_id"], edit_request(proposal, {"records": {"title": "更新操作指南"}}))
        assert edited["actions"][0]["source_action_quote"] is None
        assert edited["source_relations"]["records"]["source_action_id"] == old_identity
    finally:
        flow.close()


@pytest.mark.parametrize("options", [{"bad_source": True}, {"two_actions": True, "drop_candidate": True}])
def test_invalid_source_and_incomplete_reconciliation_never_publish_editable_proposal(tmp_path, options):
    store, _, flow, run = setup_flow(tmp_path, ReviewModel(**options))
    try:
        assert run["status"] in {"needs_review", "failed"}
        assert not run["result"]["can_edit_proposal"]
        assert not run["result"]["can_request_approval"]
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
        if options.get("drop_candidate"):
            assert len(run["result"]["candidate_preview"]) == 2
            assert not run["result"]["coverage"]["reconciliation_complete"]
    finally:
        flow.close()


@pytest.mark.parametrize("support", ["supported", "insufficient", "ambiguous", "contradicted"])
def test_calendar_derivation_is_consistent_without_upgrading_evidence(tmp_path, support):
    store, _, flow, run = setup_flow(tmp_path, ReviewModel(date_support=support))
    try:
        action = run["result"]["draft"]["actions"][0]
        assert action["due_date"] == "2026-10-16"
        assert action["due_date_derivation"] == action["field_support"]["due_date"]["derivation"]
        assert action["field_support"]["due_date"]["support"] == support
        assert action["field_support"]["due_date"]["origin"] == "meeting_inferred"
        assert (store.get_proposal("local", run["run_id"]) is not None) is (support == "supported")
    finally:
        flow.close()
