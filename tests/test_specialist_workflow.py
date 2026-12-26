"""Real LangGraph/SQLite specialist recovery; models remain deterministic/offline."""

from collections import Counter
from copy import deepcopy

from meeting_agent import specialist_review
from meeting_agent.provider import FakeModel, _before_attempt
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

SOURCE = "行动：发送指南；负责人：小陈；截止：2026-10-20。\n行动：核对材料；负责人：小王；截止：2026-10-21。"


class RecordingSpecialists(FakeModel):
    supports_specialist_review = True
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        if (stage, payload.get("role")) == self.fail:
            # The physical attempt has begun, but no result was committed.
            # The workflow must keep its existing reservation on retry.
            _before_attempt(stage, 1, {"requests": 1})
            raise RuntimeError("OFFLINE_TECHNICAL_INTERRUPTION")
        return super().complete(stage, payload)


def open_flow(directory, *, model=None, enabled=True, limit=512):
    store = Store(directory / "business.sqlite")
    model = model or RecordingSpecialists()
    flow = Workflow(store, model, directory / "checkpoints.sqlite", refactor_enabled=True,
                    specialist_review_enabled=enabled, max_model_calls=limit)
    return store, model, flow


def create_meeting(store, source=SOURCE):
    return store.create_meeting("local", MeetingInput(title="离线专业复核恢复", transcript=source,
        meeting_date="2026-10-17", meeting_timezone="Asia/Shanghai"))


def request(meeting, key="specialist-run"):
    return RunRequest(meeting_id=meeting["meeting_id"], mode="actions", scope="full",
                      question="整理全部行动项", idempotency_key=key)


def stages(model):
    return Counter(stage for stage, _ in model.calls)


def used(store, run_id):
    return store.get_refactor_run("local", run_id)["budget"]["model_calls"]["used"]


def test_completed_role_cache_survives_sqlite_reopen_and_failed_attempt_is_not_refunded(tmp_path):
    store, model, flow = open_flow(tmp_path, model=RecordingSpecialists(
        fail=("specialist_evidence", "temporal_condition")))
    meeting = create_meeting(store)
    try:
        failed = flow.start("local", request(meeting))
        run_id = failed["run_id"]
        assert failed["status"] == "failed", failed
        assert store.get_proposal("local", run_id) is None and store.list_tasks("local") == []
        before = used(store, run_id)
        assert before == 4  # extract, reconcile, completed role, interrupted role
        assert stages(model)["specialist_evidence"] == 2
    finally:
        flow.close()
        store.close()

    # Current settings deliberately differ. The existing run keeps its frozen
    # enabled flag and original limits, while reopening both actual databases.
    recovered_store, recovered_model, recovered = open_flow(tmp_path, enabled=False, limit=1)
    try:
        done = recovered.retry("local", run_id)
        assert done["status"] == "awaiting_approval", done
        assert done["config_snapshot"]["specialist_review_enabled"] is True
        assert done["config_snapshot"]["specialist_review_version"] == specialist_review.SPECIALIST_REVIEW_VERSION
        assert stages(recovered_model)["extract_window"] == stages(recovered_model)["reconcile_actions"] == 0
        assert [(stage, body.get("role")) for stage, body in recovered_model.calls] == [
            ("specialist_evidence", "temporal_condition"),
            ("specialist_compare", "action_boundary"),
            ("specialist_compare", "temporal_condition"),
        ]
        durable = recovered_store.get_refactor_run("local", run_id)
        assert durable["budget"]["model_calls"] == {"limit": 512, "used": before + 3}
        evidence_ops = [item for item in durable["operations"] if item["kind"] == "stages"
                        and item["operation_key"].startswith("stage:specialist_evidence:")]
        completed = [item for item in evidence_ops if item["status"] == "completed"]
        assert {item["result"]["output"]["role"] for item in completed} == set(specialist_review.SPECIALIST_ROLES)
        assert len(completed) == 2 and len({item["input_fingerprint"] for item in completed}) == 2
        assert len([item for item in evidence_ops if item["status"] == "failed"]) == 1
        events = recovered_store.list_events("local", run_id)
        assert any(item["event"] == "stage.reused" and item["data"]["stage"] == "specialist_evidence" for item in events)
        assert len(done["result"]["specialist_reviews"]) == 1
        assert recovered_store.list_tasks("local") == []
    finally:
        recovered.close()
        recovered_store.close()


def test_budget_exhaustion_inside_specialists_is_terminal_even_after_restart(tmp_path):
    store, model, flow = open_flow(tmp_path, limit=3)
    meeting = create_meeting(store)
    try:
        exhausted = flow.start("local", request(meeting))
        run_id = exhausted["run_id"]
        assert exhausted["status"] == "budget_exhausted", exhausted
        assert [(stage, body.get("role")) for stage, body in model.calls][-1] == (
            "specialist_evidence", "action_boundary")
        assert stages(model)["specialist_evidence"] == 1 and stages(model)["specialist_compare"] == 0
        assert used(store, run_id) == 3
        before_calls = deepcopy(model.calls)
        assert flow.retry("local", run_id)["status"] == "budget_exhausted"
        assert model.calls == before_calls and used(store, run_id) == 3
        assert store.get_proposal("local", run_id) is None and store.list_tasks("local") == []
    finally:
        flow.close()
        store.close()
    recovered_store, recovered_model, recovered = open_flow(tmp_path, limit=1000)
    try:
        still_exhausted = recovered.retry("local", run_id)
        assert still_exhausted["status"] == "budget_exhausted" and recovered_model.calls == []
        assert recovered_store.get_refactor_run("local", run_id)["budget"]["model_calls"] == {"limit": 3, "used": 3}
        assert recovered_store.get_proposal("local", run_id) is None
    finally:
        recovered.close()
        recovered_store.close()


def test_enabling_specialists_does_not_change_existing_disabled_run(tmp_path):
    store, _, flow = open_flow(tmp_path, enabled=False,
                               model=RecordingSpecialists(fail=("review_batch", None)))
    meeting = create_meeting(store)
    try:
        failed = flow.start("local", request(meeting, "disabled-existing"))
        assert failed["status"] == "failed", failed
        assert failed["config_snapshot"]["specialist_review_enabled"] is False
        assert "specialist_review_version" not in failed["config_snapshot"]
    finally:
        flow.close()
        store.close()
    recovered_store, model, recovered = open_flow(tmp_path, enabled=True)
    try:
        done = recovered.retry("local", failed["run_id"])
        assert done["status"] == "awaiting_approval", done
        assert [(stage, body.get("role")) for stage, body in model.calls] == [("review_batch", None)]
        assert "specialist_reviews" not in done["result"]
        fresh = recovered.start("local", request(meeting, "enabled-new"))
        assert fresh["status"] == "awaiting_approval", fresh
        assert fresh["config_snapshot"]["specialist_review_enabled"] is True
        assert stages(model)["specialist_evidence"] == stages(model)["specialist_compare"] == 2
        assert recovered_store.list_tasks("local") == []
    finally:
        recovered.close()
        recovered_store.close()


def test_incompatible_specialist_contract_stops_before_reusing_or_calling_stages(tmp_path, monkeypatch):
    store, _, flow = open_flow(tmp_path, model=RecordingSpecialists(
        fail=("specialist_evidence", "temporal_condition")))
    meeting = create_meeting(store)
    try:
        failed = flow.start("local", request(meeting))
        assert failed["status"] == "failed", failed
        run_id = failed["run_id"]
        before = used(store, run_id)
    finally:
        flow.close()
        store.close()
    recovered_store, model, recovered = open_flow(tmp_path)
    try:
        monkeypatch.setattr(specialist_review, "SPECIALIST_REVIEW_VERSION", "incompatible-contract")
        stopped = recovered.retry("local", run_id)
        assert stopped["status"] in {"failed", "needs_migration"}, stopped
        assert model.calls == [] and used(recovered_store, run_id) == before
        assert recovered_store.get_proposal("local", run_id) is None and recovered_store.list_tasks("local") == []
    finally:
        recovered.close()
        recovered_store.close()


def test_enabled_low_risk_action_uses_one_existing_review_without_specialist_cost(tmp_path):
    store, model, flow = open_flow(tmp_path)
    meeting = create_meeting(store, SOURCE.splitlines()[0])
    try:
        run = flow.start("local", request(meeting))
        assert run["status"] == "awaiting_approval", run
        assert stages(model)["specialist_evidence"] == stages(model)["specialist_compare"] == 0
        assert stages(model)["review_batch"] == 1 and used(store, run["run_id"]) == 3
        assert "specialist_reviews" not in run["result"]
        assert store.list_tasks("local") == []
    finally:
        flow.close()
        store.close()
