"""Candidate-loss recovery through the real graph, provenance, and SQLite.

Scripted semantic reviews deliberately expose a bad first reconciliation. They
measure contract/flow behavior, not real-model extraction accuracy.
"""

from copy import deepcopy

import pytest

from meeting_agent.evidence_units import resolve_model_draft
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import (
    ApprovalRequest,
    Draft,
    MeetingInput,
    ProposalEditRequest,
    RunRequest,
)
from meeting_agent.storage import Conflict, Store
from meeting_agent.workflow import Workflow


class ReconciliationModel(FakeModel):
    def __init__(self, *, loss=None, missing_owner=False, conditional=False):
        self.loss, self.missing_owner, self.conditional = loss, missing_owner, conditional
        self.calls = []
        self.first_issue = None

    def _extract(self, payload):
        units, actions = payload["evidence_units"], []
        for identifier, title, owner in (("records", "整理测试记录", None if self.missing_owner else "小林"),
                                         ("deploy", "检查部署清单", "小周")):
            source = next(unit for unit in units if title in unit["quote"])
            evidence_id = source["unit_id"]
            support = {"title": {"supporting_evidence_ids": [evidence_id]},
                       "owner": {"support": "supported" if owner else "insufficient",
                                 "supporting_evidence_ids": [evidence_id] if owner else []}}
            action = {"item_id": identifier, "title": title, "source_action_quote": title,
                      "owner": owner, "evidence_ids": [evidence_id], "field_support": support}
            if identifier == "records" and self.conditional:
                action.update(condition="预算批准", condition_status="unmet", semantic_status="conditional")
                support.update({key: {"supporting_evidence_ids": [evidence_id]}
                                for key in ("condition", "condition_status", "semantic_status")})
            actions.append(action)
        return Draft.model_validate(resolve_model_draft({"actions": actions}, units)).model_dump()

    @staticmethod
    def _disposition(candidate, payload, disposition, *, retained=False):
        identifiers = [unit["unit_id"] for unit in payload["evidence_units"] if any(
            unit["chunk_id"] == citation["chunk_id"] and unit["quote"] in citation["quote"]
            for citation in candidate["citations"])]
        assert identifiers
        return {"candidate_id": candidate["item_id"], "disposition": disposition,
                "target_item_id": candidate["item_id"] if retained else None,
                "evidence_ids": identifiers,
                "reason": "脚本中的错误归并判断，必须经过来源语义审核。"}

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        usage = {"provider": "scripted", "fake": True, "requests": 0}
        if stage == "extract_window":
            return self._extract(payload), usage
        if stage == "reconcile_actions" and self.loss and not payload.get("repair_round"):
            candidates = payload["candidates"]
            if self.loss == "cancel_all":
                actions = [{**deepcopy(candidate), "semantic_status": "cancelled"} for candidate in candidates]
                dispositions = [self._disposition(candidate, payload, "retained", retained=True) for candidate in candidates]
            else:
                actions = [] if self.loss == "drop_all" else [deepcopy(candidates[0])]
                retained_ids = {action["item_id"] for action in actions}
                dispositions = [self._disposition(candidate, payload,
                    "retained" if candidate["item_id"] in retained_ids else "not_action",
                    retained=candidate["item_id"] in retained_ids) for candidate in candidates]
            return {"actions": actions, "uncertainties": [], "dispositions": dispositions}, usage
        if stage == "review_batch" and self.loss and not payload.get("repair_round"):
            issue = {"code": "missing_required", "detail": "原文已确认两项独立行动，归并不能删除它们或改成取消。",
                     "item_id": None, "field_path": "actions", "claim_index": None, "action_index": None,
                     "error_type": "content_error", "evidence_ids": [payload["evidence_units"][-1]["unit_id"]],
                     "suggested_action": "repair"}
            self.first_issue = deepcopy(issue)
            return {"assessment": "incomplete", "rationale": "输入候选中的行动被错误丢弃。",
                    "missing_aspects": ["误删的已确认行动"], "issues": [issue]}, usage
        return super().complete(stage, payload)


class EmptyExtractionModel(ReconciliationModel):
    def __init__(self, *, missing_action):
        super().__init__()
        self.missing_action = missing_action

    def _extract(self, payload):
        return {"actions": [], "uncertainties": []}

    def complete(self, stage, payload):
        if stage == "reconcile_actions":
            pytest.fail("empty extraction must not invent candidate IDs through reconciliation")
        if stage == "review_batch":
            self.calls.append((stage, deepcopy(payload)))
            if self.missing_action:
                return {"assessment": "incomplete", "rationale": "原文存在已确认行动，空提取遗漏。",
                        "missing_aspects": ["未提取的行动"], "issues": [{
                            "code": "missing_required", "detail": "原文明示整理测试记录，但提取没有返回任何行动。",
                            "item_id": None, "field_path": "actions", "error_type": "content_error",
                            "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
                            "suggested_action": "clarify",
                        }]}, {"provider": "scripted", "fake": True, "requests": 0}
            return {"assessment": "complete", "rationale": "原文仅交流感受，没有确认行动。",
                    "missing_aspects": [], "issues": []}, {"provider": "scripted", "fake": True, "requests": 0}
        return super().complete(stage, payload)


@pytest.fixture
def start_journey(tmp_path):
    opened = []

    def start(model, *, transcript=None):
        if model.missing_owner:
            first = "主持人：确认整理测试记录，负责人待定。"
        elif model.conditional:
            first = "小林：确认整理测试记录，必须预算批准后才能开始；预算尚未批准。"
        else:
            first = "小林：确认整理测试记录，由我负责。"
        transcript = transcript if transcript is not None else first + "\n小周：确认检查部署清单，由我负责。"
        store = Store(tmp_path / "business.db")
        flow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True, max_model_calls=64)
        opened.append((flow, store))
        meeting = store.create_meeting("local", MeetingInput(title="候选保留回归", transcript=transcript,
                                                              meeting_date="2026-10-10", meeting_timezone="Asia/Shanghai"))
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理全部已确认或有条件的行动",
                                             mode="actions", scope="full"))
        return store, flow, run

    yield start
    for flow, store in opened:
        flow.close()
        store.close()


def calls(model, stage):
    return [payload for name, payload in model.calls if name == stage]


def dictionaries(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from dictionaries(child)
    elif isinstance(value, list):
        for child in value:
            yield from dictionaries(child)


def assert_full_issue_reaches_repair(model, repair):
    # Optional null keys may be removed by the shared serializer; every actual
    # code, detail, evidence reference, field target and suggested action stays.
    core = {key: value for key, value in model.first_issue.items() if value is not None}
    assert any(all(candidate.get(key) == value for key, value in core.items()) for candidate in dictionaries(repair))


@pytest.mark.parametrize("loss", ["drop_all", "cancel_all"])
def test_no_executable_output_still_reviews_original_candidates_and_can_repair(start_journey, loss):
    model = ReconciliationModel(loss=loss)
    store, _, run = start_journey(model)
    assert run["status"] == "awaiting_approval", run
    reviews, reconciliations = calls(model, "review_batch"), calls(model, "reconcile_actions")
    assert len(reviews) == len(reconciliations) == 2
    first_review, repair = reviews[0], reconciliations[1]
    assert first_review["draft"]["actions"] == []
    assert {item["item_id"] for item in first_review["reconciliation_candidates"]} == {"records", "deploy"}
    assert len(first_review["dispositions"]) == 2
    if loss == "drop_all":
        assert first_review["reconciliation_actions"] == []
        assert {item["disposition"] for item in first_review["dispositions"]} == {"not_action"}
    else:
        assert len(first_review["reconciliation_actions"]) == 2
        assert all(item["semantic_status"] == "cancelled" for item in first_review["reconciliation_actions"])
    assert repair["candidates"] == reconciliations[0]["candidates"]
    assert repair["previous_actions"] == first_review["reconciliation_actions"]
    assert repair["previous_dispositions"] == first_review["dispositions"]
    assert_full_issue_reaches_repair(model, repair)
    proposal = store.get_proposal("local", run["run_id"])
    assert {item["item_id"] for item in proposal["actions"]} == {"records", "deploy"}
    assert run["result"]["coverage"]["scan_complete"] and run["result"]["coverage"]["review_complete"]
    assert store.get_refactor_run("local", run["run_id"])["budget"]["content_repairs"]["used"] == 1
    assert store.list_tasks("local") == []


def test_partial_repair_receives_original_ledger_not_only_surviving_action(start_journey):
    model = ReconciliationModel(loss="drop_second")
    store, _, run = start_journey(model)
    assert run["status"] == "awaiting_approval", run
    initial, repair = calls(model, "reconcile_actions")
    assert len(repair["previous_actions"]) == 1
    assert len(repair["previous_dispositions"]) == 2
    assert {item["item_id"] for item in repair["candidates"]} == {"records", "deploy"}
    assert repair["candidates"] == initial["candidates"]
    assert {unit["unit_id"] for unit in repair["evidence_units"]} == {unit["unit_id"] for unit in initial["evidence_units"]}
    assert_full_issue_reaches_repair(model, repair)
    assert len(store.get_proposal("local", run["run_id"])["actions"]) == 2
    assert store.list_tasks("local") == []


def test_unknown_owner_survives_reconciliation_as_editable_human_completion(start_journey):
    model = ReconciliationModel(missing_owner=True)
    store, flow, run = start_journey(model)
    assert run["status"] == "needs_review", run
    proposal = store.get_proposal("local", run["run_id"])
    assert run["result"]["can_edit_proposal"] and not run["result"]["can_request_approval"]
    assert next(item for item in proposal["actions"] if item["item_id"] == "records")["owner"] is None
    assert len(calls(model, "review_batch")) == 1
    with pytest.raises(Conflict):
        flow.resume("local", run["run_id"], ApprovalRequest(proposal_hash=proposal["proposal_hash"],
                                                            revision=proposal["revision"], decision="approve"))
    changed = flow.edit_proposal("local", run["run_id"], ProposalEditRequest(
        base_revision=proposal["revision"], base_hash=proposal["proposal_hash"],
        patches={"records": {"owner": "小林"}}, reason="会后人工确认排班"))
    flow.resume("local", run["run_id"], ApprovalRequest(proposal_hash=changed["proposal_hash"],
                                                       revision=changed["revision"], decision="approve"))
    created = store.list_tasks("local")
    assert len(created) == 2
    repaired = next(item for item in created if item["item_id"] == "records")
    assert repaired["owner"] == "小林" and repaired["field_support"]["owner"]["origin"] == "human_override"


def test_reconciliation_keeps_real_condition_blocked_after_approval(start_journey):
    model = ReconciliationModel(conditional=True)
    store, flow, run = start_journey(model)
    assert run["status"] == "awaiting_approval", run
    review = calls(model, "review_batch")[0]
    assert {item["item_id"] for item in review["reconciliation_candidates"]} == {"records", "deploy"}
    assert "预算尚未批准" in "".join(item["quote"] for item in review["evidence_units"])
    proposal = store.get_proposal("local", run["run_id"])
    flow.resume("local", run["run_id"], ApprovalRequest(proposal_hash=proposal["proposal_hash"],
                                                       revision=proposal["revision"], decision="approve"))
    tasks = store.list_tasks("local")
    guarded = next(item for item in tasks if item["item_id"] == "records")
    assert guarded["condition"] == "预算批准" and guarded["condition_status"] == "unmet"
    assert guarded["status"] == "blocked_condition"


def test_empty_extraction_with_real_action_is_reviewed_and_stops_for_human_review(start_journey):
    model = EmptyExtractionModel(missing_action=True)
    store, _, run = start_journey(model, transcript="小林：确认整理测试记录，由我负责。")
    assert run["status"] == "needs_review", run
    reviews = calls(model, "review_batch")
    assert len(reviews) == 1 and reviews[0]["draft"]["actions"] == []
    assert "确认整理测试记录" in "".join(unit["quote"] for unit in reviews[0]["evidence_units"])
    assert len(store.get_scan_windows("local", run["run_id"])) == 1
    assert run["result"]["coverage"]["scan_complete"] is True
    assert not run["result"]["coverage"]["review_complete"]
    assert calls(model, "reconcile_actions") == []
    assert store.get_proposal("local", run["run_id"]) is None
    assert store.list_tasks("local") == []


def test_genuinely_empty_source_completes_only_after_explicit_empty_review(start_journey):
    model = EmptyExtractionModel(missing_action=False)
    store, _, run = start_journey(model, transcript="主持人：今天只交流阅读感受，没有形成任务或后续安排。")
    assert run["status"] == "completed", run
    reviews = calls(model, "review_batch")
    assert len(reviews) == 1 and reviews[0]["draft"]["actions"] == []
    assert "没有形成任务或后续安排" in "".join(unit["quote"] for unit in reviews[0]["evidence_units"])
    assert run["result"]["coverage"]["scan_complete"] is True
    assert run["result"]["coverage"]["review_complete"] is True
    assert calls(model, "reconcile_actions") == []
    assert store.get_proposal("local", run["run_id"]) is None
    assert store.list_tasks("local") == []
