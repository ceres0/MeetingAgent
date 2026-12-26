"""Cross-layer acceptance on the supplied source fixtures, with real side effects.

Scripted facts control the ModelPort only. Workflow, validation, approvals,
events, checkpoints and SQLite are the actual implementation.
"""

from datetime import date

import pytest
from test_refactor_semantics import FixtureWorkflowModel, fixture, fixture_wire_action

from meeting_agent.schemas import ApprovalRequest, MeetingInput, ProposalEditRequest, RunRequest
from meeting_agent.storage import Conflict, Store
from meeting_agent.workflow import Workflow


def setup_flow(tmp_path, fixture_id, extract):
    sample = fixture(fixture_id)
    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(
        title=sample["title"], transcript=sample["source_text"],
        meeting_date=date.fromisoformat(sample["meeting_datetime"][:10]),
        meeting_timezone=sample["meeting_timezone"],
    ))
    model = FixtureWorkflowModel(extract)
    flow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True)
    return sample, store, meeting, model, flow


def start_actions(flow, meeting):
    run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
        question="整理全部已确认或有条件行动", mode="actions", scope="full"))
    assert run["status"] == "awaiting_approval", run
    return run


def approve(flow, store, run):
    proposal = store.get_proposal("local", run["run_id"])
    result = flow.resume("local", run["run_id"], ApprovalRequest(
        proposal_hash=proposal["proposal_hash"], revision=proposal["revision"], decision="approve"),
        actor_id="local-cli")
    assert result["status"] == "completed", result
    return result


def report_action(payload):
    return [fixture_wire_action(payload, "提交测试报告", "小王", due_date="下周五")]


def test_human_edit_roundtrip_uses_actual_event_not_meeting_owner(tmp_path):
    """AT-025 L2 L3: FX05 actual model→revision→approval→task keeps human field provenance."""
    sample, store, meeting, _, flow = setup_flow(tmp_path, "FX05", report_action)
    try:
        run = start_actions(flow, meeting)
        old = store.get_proposal("local", run["run_id"])
        item_id = old["actions"][0]["item_id"]
        new_owner = sample["human_revision_example"]["owner"]
        changed = flow.edit_proposal("local", run["run_id"], ProposalEditRequest(
            base_revision=old["revision"], base_hash=old["proposal_hash"],
            patches={item_id: {"owner": new_owner, "due_date": "2026-10-19"}},
            reason=sample["human_revision_example"]["reason"]), actor_id="local-cli")
        # The wrapper may return the refreshed run; the business snapshot is authoritative.
        assert changed
        proposal = store.get_proposal("local", run["run_id"])
        support = proposal["actions"][0]["field_support"]["owner"]
        assert support["origin"] == "human_override"
        assert support["supporting_evidence_ids"] == []
        assert support["human_change_event_id"]
        assert new_owner not in meeting["transcript"]
        approve(flow, store, run)
        task = store.list_tasks("local")[0]
        assert task["owner"] == new_owner and task["due_date"] == "2026-10-19"
        assert task["field_support"]["owner"] == support
        history = store.list_proposal_versions("local", run["run_id"])
        assert history[0]["actions"][0]["owner"] == sample["expected_facts"]["owner"]
        assert len(history) == 2
    finally:
        flow.close()
        store.close()


def test_reextract_same_source_with_different_title_keeps_one_task(tmp_path):
    """AT-035 AT-038 L2 L3: FX05 separate runs/paraphrased title share exact source anchor and preserve old task."""
    _, store, meeting, model, flow = setup_flow(tmp_path, "FX05", report_action)
    try:
        first = start_actions(flow, meeting)
        approve(flow, store, first)
        original = store.list_tasks("local")[0]

        def paraphrase(payload):
            action = report_action(payload)[0]
            action["title"] = "测试报告提交"
            # The exact source phrase remains a separate identity discriminator.
            assert action["source_action_quote"] == "提交测试报告"
            return [action]

        model.extract = paraphrase
        second = start_actions(flow, meeting)
        assert first["run_id"] != second["run_id"]
        proposal = store.get_proposal("local", second["run_id"])
        relations = proposal["source_relations"]
        relation = relations[proposal["actions"][0]["item_id"]]
        assert relation["status"] == "already_created"
        assert relation["task_id"] == original["task_id"]
        assert relation["source_action_id"] == original["source_action_id"]
        result = approve(flow, store, second)
        assert result["result"]["tasks"][0]["already_created"] is True
        assert result["result"]["tasks"][0]["task_id"] == original["task_id"]
        assert store.list_tasks("local") == [original]
    finally:
        flow.close()
        store.close()


def test_same_sentence_two_source_actions_remain_distinct(tmp_path):
    """AT-036 L2 L3: FX07 two actions share a source sentence but have separate exact source identities."""
    def extract(payload):
        return [fixture_wire_action(payload, phrase, "小林")
                for phrase in ("整理测试记录", "更新操作指南")]

    sample, store, meeting, _, flow = setup_flow(tmp_path, "FX07", extract)
    try:
        run = start_actions(flow, meeting)
        approve(flow, store, run)
        tasks = store.list_tasks("local")
        assert {task["title"] for task in tasks} == {item["title"] for item in sample["expected_facts"]["independent_actions"]}
        assert len({task["source_action_id"] for task in tasks}) == len(tasks) == 2
        assert len({task["task_id"] for task in tasks}) == 2
    finally:
        flow.close()
        store.close()


def test_uncertain_source_identity_requires_review_without_creating_task(tmp_path):
    """AT-037 L2 L3: a similar unanchored paraphrase is not merged or automatically created."""
    _, store, meeting, model, flow = setup_flow(tmp_path, "FX05", report_action)
    try:
        first = start_actions(flow, meeting)
        approve(flow, store, first)
        original = store.list_tasks("local")

        def uncertain(payload):
            action = report_action(payload)[0]
            action.update(title="提交相关测试资料", source_action_quote=None)
            return [action]

        model.extract = uncertain
        second = start_actions(flow, meeting)
        proposal = store.get_proposal("local", second["run_id"])
        assert proposal["source_relations"][proposal["actions"][0]["item_id"]]["status"] == "possible_duplicate"
        result = flow.resume("local", second["run_id"], ApprovalRequest(
            proposal_hash=proposal["proposal_hash"], revision=proposal["revision"], decision="approve"),
            actor_id="local-cli")
        assert result["status"] == "needs_review"
        assert result["result"]["tasks"][0]["status"] == "possible_duplicate"
        assert result["result"]["tasks"][0]["task_id"] is None
        assert store.list_tasks("local") == original
    finally:
        flow.close()
        store.close()


def test_condition_joint_evidence_reaches_review_and_stays_blocked_after_approval(tmp_path):
    """AT-019 AT-023 L2 L3: FX03 task/owner/condition and unmet evidence all reach review; approval preserves unmet."""
    def extract(payload):
        action = fixture_wire_action(payload, "联系供应商报价", "小王", semantic_status="conditional",
                                    condition="预算批准", condition_status="unmet")
        condition_ids = [unit["unit_id"] for unit in payload["evidence_units"] if "尚未批准" in unit["quote"]]
        assert condition_ids
        action["field_support"]["condition_status"] = {"origin": "meeting_explicit", "support": "supported",
                                                      "supporting_evidence_ids": condition_ids}
        return [action]

    sample, store, meeting, model, flow = setup_flow(tmp_path, "FX03", extract)
    try:
        run = start_actions(flow, meeting)
        reviews = [payload for stage, payload in model.calls if stage == "review_batch"]
        assert reviews
        provided = "".join(unit["quote"] for unit in reviews[-1]["evidence_units"])
        for necessary in ("才由小王联系供应商报价", "预算目前尚未批准", "预算批准前不要联系供应商"):
            assert necessary in provided
        assert len(reviews[-1]["evidence_units"]) >= 3
        approve(flow, store, run)
        task = store.list_tasks("local")[0]
        assert task["status"] == "blocked_condition"
        assert task["condition_status"] == sample["expected_facts"]["condition_status"] == "unmet"
        assert task["condition"] == sample["expected_facts"]["condition"]
    finally:
        flow.close()
        store.close()


def test_changed_source_cannot_reinterpret_approved_offsets(tmp_path):
    """AT-050 L2 L3: FX07 real workflow proposal retains old immutable source and rejects source drift before execution."""
    def extract(payload):
        return [fixture_wire_action(payload, "整理测试记录", "小林")]

    _, store, meeting, _, flow = setup_flow(tmp_path, "FX07", extract)
    try:
        run = start_actions(flow, meeting)
        proposal = store.get_proposal("local", run["run_id"])
        old_citations = proposal["actions"][0]["citations"]
        with store._connection(write=True) as connection:
            connection.execute("UPDATE meetings SET transcript=? WHERE meeting_id=?",
                               (meeting["transcript"].replace("小林", "小周"), meeting["meeting_id"]))
        original = store.get_source_version("local", meeting["meeting_id"], meeting["source_revision"])
        assert original["transcript"] == meeting["transcript"]
        for citation in old_citations:
            assert original["transcript"][citation["char_start"]:citation["char_end"]] == citation["quote"]
        with pytest.raises(Conflict):
            approve(flow, store, run)
        assert store.list_tasks("local") == []
    finally:
        flow.close()
        store.close()
