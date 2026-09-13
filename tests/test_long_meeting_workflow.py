from collections import Counter

import pytest

from meeting_agent.provider import FakeModel, ModelError
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

EVIDENCE = "团体督导以40人为宜，屏幕容量是40，而且需要观察整个团体。"


class CoverageModel(FakeModel):
    def __init__(self, assessment_after_repair="complete"):
        self.calls = Counter()
        self.payloads = []
        self.assessment_after_repair = assessment_after_repair

    def complete(self, stage, payload):
        self.calls[stage] += 1
        self.payloads.append((stage, payload))
        usage = {"provider": "fake", "model": "coverage-fixture", "requests": 0}
        if stage == "plan":
            return {"queries": ["团体督导 人数 理由"], "aspects": ["人数", "原因"], "rationale": "查找事实及理由"}, usage
        if stage == "draft":
            chunk = next(c for c in payload["evidence"] if EVIDENCE in c["text"])
            answer = "人数是40。" if self.calls["draft"] == 1 else EVIDENCE
            return {"answer": [{"text": answer, "citations": [{"chunk_id": chunk["chunk_id"], "quote": EVIDENCE}]}],
                    "actions": [], "uncertainties": [], "insufficient_evidence": False}, usage
        assert stage == "review"
        assessment = "incomplete" if self.calls["review"] == 1 else self.assessment_after_repair
        return {"assessment": assessment,
                "missing_aspects": [] if assessment == "complete" else ["补充来源中的约束和目的"],
                "rationale": "对照问题与给定证据检查覆盖"}, usage


def make_flow(tmp_path, model, *, long=True):
    source = "主持人：" + EVIDENCE + "\n"
    if long:
        source += "\n".join(f"记录员{i}：这是日常排班背景，资料整理与通用行政事项。" for i in range(240))
    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title="覆盖检查", transcript=source))
    return store, meeting, Workflow(store, model, tmp_path / "checkpoints.db")


def test_long_qa_repairs_semantic_coverage_once_and_preserves_both_drafts(tmp_path):
    model = CoverageModel()
    store, meeting, flow = make_flow(tmp_path, model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导多少人，为什么？"))
        assert run["status"] == "completed"
        assert model.calls == {"plan": 1, "draft": 2, "review": 2}
        assert run["result"]["repair_count"] == 1
        history = run["result"]["draft_history"]
        assert len(history) == 2
        assert history[0]["draft"]["answer"][0]["text"] == "人数是40。"
        assert history[0]["coverage_review"]["assessment"] == "incomplete"
        assert history[1]["coverage_review"]["assessment"] == "complete"
        assert run["result"]["retrieval_diagnostics"]
        review_payloads = [p for stage, p in model.payloads if stage == "review"]
        assert all(set(p) == {"question", "mode", "aspects", "evidence", "draft"} for p in review_payloads)
        assert "补充来源中的约束和目的" in [p for stage, p in model.payloads if stage == "draft"][1]["errors"]
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_review_does_not_loop_or_approve_when_repair_still_incomplete(tmp_path):
    model = CoverageModel(assessment_after_repair="incomplete")
    store, meeting, flow = make_flow(tmp_path, model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导多少人，为什么？"))
        assert run["status"] == "needs_review"
        assert model.calls == {"plan": 1, "draft": 2, "review": 2}
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_short_question_keeps_original_single_generation_path(tmp_path):
    model = CoverageModel()
    _, meeting, flow = make_flow(tmp_path, model, long=False)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导人数是什么？"))
        assert run["status"] == "completed"
        assert model.calls == {"plan": 1, "draft": 1}
        assert not run["result"]["review_required"]
    finally:
        flow.close()


def test_multi_part_explanation_is_checked_even_when_source_fits_budget(tmp_path):
    model = CoverageModel()
    _, meeting, flow = make_flow(tmp_path, model, long=False)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导多少人，为什么？"))
        assert run["status"] == "completed"
        assert run["result"]["review_required"]
        assert model.calls == {"plan": 1, "draft": 2, "review": 2}
    finally:
        flow.close()


def test_insufficient_context_does_not_regenerate_unsupported_facts(tmp_path):
    class Insufficient(CoverageModel):
        def complete(self, stage, payload):
            result, usage = super().complete(stage, payload)
            if stage == "review":
                result = {"assessment": "insufficient", "missing_aspects": ["缺少所需上下文"], "rationale": "不能从证据中补齐"}
            return result, usage

    model = Insufficient()
    store, meeting, flow = make_flow(tmp_path, model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导人数与理由？"))
        assert run["status"] == "needs_review"
        assert model.calls == {"plan": 1, "draft": 1, "review": 1}
        assert store.list_tasks("local") == []
    finally:
        flow.close()


@pytest.mark.parametrize("mode", ["qa", "actions"])
def test_review_is_not_called_without_any_evidence(tmp_path, mode):
    class Unrelated(FakeModel):
        def __init__(self):
            self.calls = Counter()

        def complete(self, stage, payload):
            self.calls[stage] += 1
            assert stage == "plan"
            return {"queries": ["zqxpzyv"], "aspects": [], "rationale": "查找"}, {}

    model = Unrelated()
    _, meeting, flow = make_flow(tmp_path, model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="zqxpzyv", mode=mode))
        assert run["status"] == "insufficient_evidence"
        assert model.calls == {"plan": 1}
    finally:
        flow.close()


def test_long_action_review_cannot_create_proposal_until_quality_gate_passes(tmp_path):
    class IncompleteActions(FakeModel):
        def __init__(self):
            self.calls = Counter()

        def complete(self, stage, payload):
            self.calls[stage] += 1
            if stage == "review":
                return {"assessment": "incomplete", "missing_aspects": ["任务范围仍需核对"],
                        "rationale": "需要进一步复核"}, {}
            return super().complete(stage, payload)

    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title="长行动", transcript=
        "行动：补充回归用例；负责人：王敏；截止：周五。\n" + "记录员：例行背景讨论。\n" * 800))
    model = IncompleteActions()
    flow = Workflow(store, model, tmp_path / "checkpoints.db")
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="确认的行动与负责人？", mode="actions"))
        assert run["status"] == "needs_review"
        assert run["result"]["draft"]["actions"]
        assert model.calls == {"plan": 1, "draft": 2, "review": 2}
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_review_failure_can_resume_without_regenerating_completed_draft(tmp_path):
    class ReviewFailsOnce(CoverageModel):
        def __init__(self):
            super().__init__()
            self.failed = False

        def complete(self, stage, payload):
            if stage == "review" and not self.failed:
                self.failed = True
                self.calls[stage] += 1
                raise ModelError("PROVIDER_TRANSIENT_ERROR", {"unknown_usage": True})
            if stage == "review":
                self.calls[stage] += 1
                return {"assessment": "complete", "missing_aspects": [], "rationale": "已检查"}, {}
            return super().complete(stage, payload)

    model = ReviewFailsOnce()
    _, meeting, flow = make_flow(tmp_path, model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="团体督导人数与理由？"))
        assert run["status"] == "failed"
        assert len(run["result"]["draft_history"]) == 1
        restored = flow.retry("local", run["run_id"])
        assert restored["status"] == "completed"
        assert model.calls == {"plan": 1, "draft": 1, "review": 2}
        assert len(restored["result"]["draft_history"]) == 1
    finally:
        flow.close()
