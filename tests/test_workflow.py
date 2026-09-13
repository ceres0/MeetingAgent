import json
import multiprocessing
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from meeting_agent.provider import FakeModel, ModelError
from meeting_agent.schemas import ApprovalRequest, Draft, MeetingInput, RunRequest
from meeting_agent.storage import Conflict, NotFound, Store
from meeting_agent.workflow import Workflow

TRANSCRIPT = "行动：补充回归测试；负责人：王敏；截止：周五。\n行动：整理验收记录；负责人：李明；截止：下周一。"


class CountingModel(FakeModel):
    def __init__(self):
        self.calls = Counter()
        self.draft_payloads = []

    def complete(self, stage, payload):
        self.calls[stage] += 1
        if stage == "draft":
            self.draft_payloads.append(payload)
        return super().complete(stage, payload)


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(
        title="交付评审", meeting_date=date(2026, 9, 10), transcript=TRANSCRIPT,
    ))
    model = CountingModel()
    checkpoint = tmp_path / "checkpoints.sqlite"
    workflow = Workflow(store, model, checkpoint)
    yield store, meeting, model, workflow, checkpoint
    workflow.close()


def request(meeting, **kwargs):
    return RunRequest(meeting_id=meeting["meeting_id"], question="提取行动、负责人和截止时间", mode="actions", **kwargs)


def approval(run, decision="approve"):
    return ApprovalRequest(proposal_hash=run["result"]["proposal_hash"], decision=decision)


def test_approval_survives_reconstruction_and_is_idempotent(setup):
    store, meeting, model, workflow, checkpoint = setup
    run = workflow.start("local", request(meeting))
    assert run["status"] == "awaiting_approval"
    assert store.list_tasks("local") == []
    assert run["result"]["limitations"]
    assert model.calls == {"plan": 1, "draft": 1}
    workflow.close()
    recovered = Workflow(store, CountingModel(), checkpoint)
    try:
        assert recovered.get("local", run["run_id"])["status"] == "awaiting_approval"
        done = recovered.resume("local", run["run_id"], approval(run))
        assert done["status"] == "completed"
        assert done["result"]["tasks"]
        task_ids = {task["task_id"] for task in store.list_tasks("local")}
        again = recovered.resume("local", run["run_id"], approval(run))
        assert again["status"] == "completed"
        assert {task["task_id"] for task in store.list_tasks("local")} == task_ids
        with pytest.raises(Conflict):
            recovered.resume("local", run["run_id"], approval(run, "reject"))
    finally:
        recovered.close()


def test_rejection_is_durable_and_cannot_be_reversed(setup):
    store, meeting, _, workflow, _ = setup
    run = workflow.start("local", request(meeting))
    rejected = workflow.resume("local", run["run_id"], approval(run, "reject"))
    assert rejected["status"] == "rejected"
    assert workflow.retry("local", run["run_id"])["status"] == "rejected"
    assert workflow.resume("local", run["run_id"], approval(run, "reject"))["status"] == "rejected"
    with pytest.raises(Conflict):
        workflow.resume("local", run["run_id"], approval(run))
    assert store.list_tasks("local") == []


def test_qa_has_no_proposal_or_tasks(setup):
    store, meeting, _, workflow, _ = setup
    run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="王敏负责什么？"))
    assert run["status"] == "completed"
    assert run["result"]["draft"]["answer"]
    assert store.get_proposal("local", run["run_id"]) is None
    assert store.list_tasks("local") == []
    with pytest.raises(Conflict):
        workflow.resume("local", run["run_id"], ApprovalRequest(proposal_hash="0" * 64, decision="approve"))


def test_no_evidence_abstains_without_draft_call(setup):
    store, meeting, model, workflow, _ = setup
    run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="zqxvplutoniumquantum"))
    assert run["status"] == "insufficient_evidence"
    assert run["result"]["draft"]["insufficient_evidence"] is True
    assert run["result"]["evidence"] == []
    assert model.calls == {"plan": 1}
    assert store.list_tasks("local") == []


class BadOwnerModel(CountingModel):
    def complete(self, stage, payload):
        draft, usage = super().complete(stage, payload)
        if stage == "draft":
            for action in draft["actions"]:
                action["owner"] = None
        return draft, usage


def test_missing_owner_has_one_repair_then_needs_review(setup):
    store, meeting, _, workflow, _ = setup
    model = BadOwnerModel()
    workflow.model = model
    run = workflow.start("local", request(meeting))
    assert run["status"] == "needs_review"
    assert model.calls == {"plan": 1, "draft": 2}
    assert model.draft_payloads[1]["errors"]
    assert model.draft_payloads[1]["previous_draft"]
    assert run["result"]["repair_count"] == 1
    assert any("owner_missing" in error for error in run["result"]["validation_errors"])
    assert store.get_proposal("local", run["run_id"]) is None
    assert store.list_tasks("local") == []


def test_one_repair_can_correct_a_fabricated_reference(setup):
    class RepairModel(CountingModel):
        def complete(self, stage, payload):
            output, usage = super().complete(stage, payload)
            if stage == "draft" and self.calls[stage] == 1:
                output["actions"][0]["citations"][0]["chunk_id"] = "fabricated"
            return output, usage

    _, meeting, _, workflow, _ = setup
    model = RepairModel()
    workflow.model = model
    run = workflow.start("local", request(meeting))
    assert run["status"] == "awaiting_approval"
    assert model.calls == {"plan": 1, "draft": 2}
    assert run["result"]["validation_errors"] == []


def test_qa_model_cannot_smuggle_actions(setup):
    class ActionInQAModel(CountingModel):
        def complete(self, stage, payload):
            return super().complete(stage, dict(payload, mode="actions"))

    store, meeting, _, workflow, _ = setup
    workflow.model = ActionInQAModel()
    run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="王敏的行动"))
    assert run["status"] == "needs_review"
    assert "qa.actions_forbidden" in run["result"]["validation_errors"]
    assert store.list_tasks("local") == []


def test_provider_failure_is_redacted_and_retry_uses_same_checkpoint(setup):
    class FailsOnce(CountingModel):
        def complete(self, stage, payload):
            if stage == "draft" and not self.calls[stage]:
                self.calls[stage] += 1
                raise ModelError("secret-provider-message-DO-NOT-PERSIST", {
                    "provider": "fake", "input_tokens": 17, "output_tokens": 3,
                    "unknown_usage": True,
                })
            return super().complete(stage, payload)

    store, meeting, _, workflow, checkpoint = setup
    model = FailsOnce()
    workflow.model = model
    req = request(meeting)
    failed = workflow.start("local", req)
    assert failed["status"] == "failed"
    assert failed["error"] == {"code": "WORKFLOW_EXECUTION_FAILED", "retryable": True}
    assert "secret-provider-message" not in json.dumps(failed)
    assert "secret-provider-message" not in json.dumps(store.list_events("local", failed["run_id"]))
    assert b"secret-provider-message" not in checkpoint.read_bytes()
    assert failed["result"]["usage"][-1]["unknown_usage"] is True
    assert failed["result"]["usage"][-1]["input_tokens"] == 17
    assert workflow.start("local", req)["run_id"] == failed["run_id"]
    retried = workflow.retry("local", failed["run_id"])
    assert retried["run_id"] == failed["run_id"]
    assert retried["status"] == "awaiting_approval"
    assert model.calls == {"plan": 1, "draft": 2}
    assert len(retried["result"]["usage"]) == 3


def test_task_commit_before_checkpoint_failure_replays_once(setup, monkeypatch):
    store, meeting, _, workflow, _ = setup
    run = workflow.start("local", request(meeting))
    original = store.execute_proposal
    calls = 0

    def fail_after_commit(*args):
        nonlocal calls
        calls += 1
        tasks = original(*args)
        if calls == 1:
            raise RuntimeError("secret storage message after commit")
        return tasks

    monkeypatch.setattr(store, "execute_proposal", fail_after_commit)
    failed = workflow.resume("local", run["run_id"], approval(run))
    assert failed["status"] == "failed"
    tasks = store.list_tasks("local")
    assert tasks
    with pytest.raises(Conflict):
        workflow.resume("local", run["run_id"], approval(run, "reject"))
    recovered = workflow.resume("local", run["run_id"], approval(run))
    assert recovered["status"] == "completed"
    assert recovered["result"]["tasks"] == tasks
    assert store.list_tasks("local") == tasks
    assert calls == 2


def test_proposal_commit_before_checkpoint_failure_replays_safely(setup, monkeypatch):
    store, meeting, _, workflow, _ = setup
    original = store.save_proposal
    calls = 0

    def fail_after_commit(*args):
        nonlocal calls
        calls += 1
        proposal = original(*args)
        if calls == 1:
            raise RuntimeError("proposal write committed")
        return proposal

    monkeypatch.setattr(store, "save_proposal", fail_after_commit)
    failed = workflow.start("local", request(meeting))
    assert failed["status"] == "failed"
    proposal = store.get_proposal("local", failed["run_id"])
    recovered = workflow.retry("local", failed["run_id"])
    assert recovered["status"] == "awaiting_approval"
    assert recovered["result"]["proposal_hash"] == proposal["proposal_hash"]
    assert store.list_tasks("local") == []


class SimulatedProcessLoss(BaseException):
    pass


def test_committed_decision_recovers_after_process_loss(setup, monkeypatch):
    store, meeting, _, workflow, checkpoint = setup
    run = workflow.start("local", request(meeting))

    def crash(*args):
        raise SimulatedProcessLoss()

    monkeypatch.setattr(workflow, "_drive", crash)
    with pytest.raises(SimulatedProcessLoss):
        workflow.resume("local", run["run_id"], approval(run))
    assert store.get_proposal("local", run["run_id"])["status"] == "approved"
    workflow.close()
    recovered = Workflow(store, FakeModel(), checkpoint)
    try:
        done = recovered.retry("local", run["run_id"])
        assert done["status"] == "completed"
        assert store.list_tasks("local")
    finally:
        recovered.close()


def test_get_repairs_business_status_after_final_checkpoint(setup, monkeypatch):
    store, meeting, _, workflow, checkpoint = setup
    run = workflow.start("local", request(meeting))
    original = store.update_run

    def crash_before_projection(*args, **fields):
        if fields.get("status") == "completed":
            raise SimulatedProcessLoss()
        return original(*args, **fields)

    monkeypatch.setattr(store, "update_run", crash_before_projection)
    with pytest.raises(SimulatedProcessLoss):
        workflow.resume("local", run["run_id"], approval(run))
    monkeypatch.setattr(store, "update_run", original)
    assert store.get_run("local", run["run_id"])["status"] == "running"
    workflow.close()
    recovered = Workflow(store, FakeModel(), checkpoint)
    try:
        done = recovered.get("local", run["run_id"])
        assert done["status"] == "completed"
        assert done["result"]["tasks"] == store.list_tasks("local")
    finally:
        recovered.close()


def test_two_workflow_instances_serialize_same_idempotency_key(setup):
    store, meeting, model, first, checkpoint = setup
    second_model = CountingModel()
    second = Workflow(store, second_model, checkpoint)
    req = request(meeting, idempotency_key="same-input")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(item.start, "local", req) for item in [first, second]]
            runs = [future.result(timeout=20) for future in futures]
        assert len({run["run_id"] for run in runs}) == 1
        assert {run["status"] for run in runs} == {"awaiting_approval"}
        assert model.calls["plan"] + second_model.calls["plan"] == 1
        assert model.calls["draft"] + second_model.calls["draft"] == 1
    finally:
        second.close()


def _process_start(db_path, checkpoint_path, request_dict, results):
    workflow = Workflow(Store(db_path), FakeModel(), checkpoint_path)
    try:
        run = workflow.start("local", RunRequest.model_validate(request_dict))
        results.put((run["run_id"], run["status"]))
    finally:
        workflow.close()


def test_flock_serializes_separate_processes(setup):
    store, meeting, _, workflow, checkpoint = setup
    workflow.close()
    context = multiprocessing.get_context("spawn")
    results = context.Queue()
    req = request(meeting, idempotency_key="two-processes")
    workers = [context.Process(target=_process_start, args=(
        str(checkpoint.parent / "business.sqlite"), str(checkpoint), req.model_dump(), results,
    )) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=30)
            assert worker.exitcode == 0
        runs = [results.get(timeout=5) for _ in workers]
        assert len(set(runs)) == 1
        assert runs[0][1] == "awaiting_approval"
        usages = [event for event in store.list_events("local", runs[0][0]) if event["event"] == "model.usage"]
        assert len(usages) == 2
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        results.close()


def test_workspace_scope_and_stale_approval_hash(setup):
    store, meeting, _, workflow, _ = setup
    run = workflow.start("local", request(meeting))
    with pytest.raises(NotFound):
        workflow.get("another", run["run_id"])
    with pytest.raises(NotFound):
        workflow.resume("another", run["run_id"], approval(run))
    with pytest.raises(Conflict):
        workflow.resume("local", run["run_id"], ApprovalRequest(proposal_hash="0" * 64, decision="approve"))
    assert store.list_tasks("local") == []


def test_pending_approval_cannot_be_bypassed_by_retry(setup):
    store, meeting, model, workflow, _ = setup
    run = workflow.start("local", request(meeting))
    assert workflow.retry("local", run["run_id"])["status"] == "awaiting_approval"
    assert model.calls == {"plan": 1, "draft": 1}
    assert store.list_tasks("local") == []


def test_abstention_from_model_ends_without_approval(setup):
    class AbstainingModel(CountingModel):
        def complete(self, stage, payload):
            output, usage = super().complete(stage, payload)
            if stage == "draft":
                output = Draft(insufficient_evidence=True, uncertainties=["缺少充分上下文"]).model_dump()
            return output, usage

    store, meeting, _, workflow, _ = setup
    workflow.model = AbstainingModel()
    run = workflow.start("local", request(meeting))
    assert run["status"] == "insufficient_evidence"
    assert store.get_proposal("local", run["run_id"]) is None
