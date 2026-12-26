"""Cache reuse is logical work, never a second physical usage record."""

from copy import deepcopy

from meeting_agent.provider import FakeModel
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow


class CostedOfflineModel(FakeModel):
    supports_specialist_review = True
    def __init__(self):
        self.calls = []

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        output, usage = super().complete(stage, payload)
        return output, {**usage, "requests": 1, "input_tokens": 10, "output_tokens": 5}


def test_specialist_cache_reuse_preserves_physical_usage_and_budget(tmp_path):
    store = Store(tmp_path / "business.db")
    model = CostedOfflineModel()
    meeting = store.create_meeting("local", MeetingInput(title="两个行动", transcript=
        "行动：准备报告；负责人：李明。\n行动：发送指南；负责人：王芳。"))
    flow = Workflow(store, model, tmp_path / "checkpoint.db", specialist_review_enabled=True)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理全部行动",
                                            mode="actions", scope="full"))
        assert run["status"] == "awaiting_approval"
        assert len([stage for stage, _ in model.calls if stage.startswith("specialist_")]) == 4
        comparison = next(payload for stage, payload in model.calls if stage == "specialist_compare")
        payload = {key: value for key, value in comparison.items() if key not in {"role", "source_report", "specialist_contract"}}
        state = flow.graph.get_state(flow._config("local", run["run_id"])).values
        before = store.get_refactor_run("local", run["run_id"])["budget"]
        usage_before = [event for event in store.list_events("local", run["run_id"]) if event["event"] == "model.usage"]
        count = len(model.calls)
        review, _ = flow._action_review(state, payload)
        assert review["assessment"] == "complete"
        assert len(model.calls) == count
        assert store.get_refactor_run("local", run["run_id"])["budget"] == before
        usage_after = [event for event in store.list_events("local", run["run_id"]) if event["event"] == "model.usage"]
        assert usage_after == usage_before
        audits = [event["data"] for event in store.list_events("local", run["run_id"]) if event["event"] == "specialist.review"]
        assert audits[-1]["logical_calls"] == 4 and audits[-1]["recorded_requests"] == 0
        assert all(item["cache_reused"] and item["requests"] == 0 for item in audits[-1]["usage"])
    finally:
        flow.close()
