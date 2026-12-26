"""Real SQLite and workflow acceptance for producer delivery and revisions."""

import time
from collections import Counter
from contextlib import contextmanager

import pytest

from meeting_agent.producer import phase_readiness
from meeting_agent.product_jobs import ProductJobs
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import ApprovalRequest, MeetingInput
from meeting_agent.storage import Conflict, NotFound, Store
from meeting_agent.workflow import Workflow

SOURCE = "主持人：行动：整理测试记录；负责人：李明；截止：2026-10-20。"


class RecordingFake(FakeModel):
    def __init__(self):
        self.calls = Counter()

    def complete(self, stage, payload):
        self.calls[stage] += 1
        output, usage = super().complete(stage, payload)
        if stage == "plan":
            # Fix evidence selection for these orchestration tests. This fake
            # does not assess semantic retrieval or real model answer quality.
            output["queries"] = ["主持人"]
        return output, usage


class IncompleteReview(RecordingFake):
    def complete(self, stage, payload):
        if stage == "review_batch":
            return {"assessment": "incomplete", "missing_aspects": ["最终交付目标"],
                    "rationale": "离线分支测试：复核不通过。"}, {"fake": True, "requests": 1}
        return super().complete(stage, payload)


@contextmanager
def runtime(tmp_path, *, transcript=SOURCE, model=None, **options):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("alpha", MeetingInput(title="发布会议", transcript=transcript,
        meeting_date="2026-10-17", meeting_timezone="Asia/Shanghai"))
    model = model or RecordingFake()
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite", **options)
    jobs = ProductJobs(store, flow)
    try:
        yield store, meeting, model, flow, jobs
    finally:
        jobs.close()
        flow.close()
        store.close()


def wait_job(jobs, job_id):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        job = jobs.get("alpha", job_id)
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(0.01)
    pytest.fail("offline producer worker did not finish")


def analyze(jobs, meeting):
    return wait_job(jobs, jobs.start("alpha", meeting["meeting_id"], "analysis", "", "initial")["job_id"])


def test_complete_action_proposal_is_ready_and_reads_live_approval(tmp_path):
    with runtime(tmp_path) as (store, meeting, _, flow, jobs):
        job = analyze(jobs, meeting)
        assert job["status"] == "completed"
        assert job["delivery"]["readiness"] == "ready_for_approval" and job["delivery"]["ready"]
        assert [item["readiness"] for item in job["delivery"]["phase_results"]] == ["answered", "ready_for_approval"]
        proposal = store.get_proposal("alpha", job["run_id"])
        flow.resume("alpha", job["run_id"], ApprovalRequest(proposal_hash=proposal["proposal_hash"],
            revision=proposal["revision"], decision="approve"))
        live = jobs.get("alpha", job["job_id"])
        assert live["delivery"]["readiness"] == "completed"
        assert live["delivery"]["phase_results"][1]["proposal_revision"] == proposal["revision"]
        assert len(store.list_tasks("alpha")) == 1


def test_complete_empty_scan_is_a_valid_no_actions_deliverable(tmp_path):
    with runtime(tmp_path, transcript="主持人：今天仅讨论背景，没有确认行动。") as (store, meeting, _, _, jobs):
        job = analyze(jobs, meeting)
        assert job["status"] == "completed"
        assert job["delivery"]["readiness"] == "no_actions" and job["delivery"]["ready"]
        assert store.get_proposal("alpha", job["run_id"]) is None
        assert store.list_tasks("alpha") == []


def test_scan_cap_keeps_finished_job_distinct_from_incomplete_delivery(tmp_path):
    with runtime(tmp_path, transcript=SOURCE * 10, scan_window_chars=100, scan_overlap_chars=10,
                 max_scan_windows=1) as (_, meeting, _, _, jobs):
        job = analyze(jobs, meeting)
        assert job["status"] == "completed" and job["run"]["status"] == "incomplete"
        assert job["delivery"]["readiness"] == "incomplete"
        assert not job["delivery"]["ready"] and job["delivery"]["blockers"] == ["actions"]


def test_unreviewed_content_has_a_review_delivery_even_without_proposal(tmp_path):
    with runtime(tmp_path, model=IncompleteReview()) as (store, meeting, _, _, jobs):
        job = analyze(jobs, meeting)
        assert job["run"]["status"] == "needs_review", job
        assert store.get_proposal("alpha", job["run_id"]) is None
        assert job["delivery"]["readiness"] == "needs_review"
        assert not job["delivery"]["ready"]


@pytest.mark.parametrize(("phase", "run", "expected"), [
    ("question", {"status": "completed", "result": {"draft": {"answer": []}}}, "incomplete"),
    ("question", {"status": "insufficient_evidence", "result": {}}, "insufficient_evidence"),
    ("question", {"status": "completed", "result": {"response": {"kind": "clarify"}}}, "needs_review"),
    ("actions", {"status": "completed", "result": {"draft": {"actions": []}}}, "incomplete"),
    ("actions", {"status": "budget_exhausted", "result": {}}, "failed"),
])
def test_invocation_completion_alone_never_implies_readiness(phase, run, expected):
    assert phase_readiness(phase, run) == expected


def test_human_review_can_replace_semantic_review_but_never_missing_source_coverage():
    run = {"status": "needs_review", "result": {
        "coverage": {"scan_complete": True, "reconciliation_complete": False, "review_complete": False},
        "human_review_resolution": {"source_reviewed": True},
    }}
    proposal = {"status": "awaiting_approval"}
    assert phase_readiness("actions", run, proposal) == "ready_for_approval"
    run["result"]["coverage"]["scan_complete"] = False
    assert phase_readiness("actions", run, proposal) == "needs_review"
    run["result"]["coverage"]["scan_complete"] = True
    run["result"].pop("human_review_resolution")
    assert phase_readiness("actions", run, proposal) == "needs_review"


def test_human_all_excluded_receipt_is_no_actions_only_after_complete_source_scan():
    run = {"status": "completed", "result": {
        "draft": {"actions": []},
        "coverage": {"scan_complete": True, "reconciliation_complete": False, "review_complete": False},
        "human_review_resolution": {"source_reviewed": True},
    }}
    receipt = {"status": "no_actions"}
    assert phase_readiness("actions", run, receipt) == "no_actions"
    run["result"]["coverage"]["scan_complete"] = False
    assert phase_readiness("actions", run, receipt) == "incomplete"
    run["result"]["coverage"]["scan_complete"] = True
    run["result"].pop("human_review_resolution")
    assert phase_readiness("actions", run, receipt) == "incomplete"


def test_summary_revision_reuses_actions_and_budget_without_new_approval(tmp_path):
    with runtime(tmp_path) as (store, meeting, model, _, jobs):
        first = analyze(jobs, meeting)
        before_calls = model.calls.copy()
        before_budget = store.get_refactor_run("alpha", first["run_id"])["budget"]
        before_proposal = store.get_proposal("alpha", first["run_id"])
        with store._connection() as db:
            before_rows = [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in
                           ("product_jobs", "runs", "product_job_plans", "product_job_artifacts", "events")]
        patch = {"summary": "只概括已确认的决定，保持原文引用。"}
        preview = jobs.revision_preview("alpha", first["job_id"], 1, patch)
        assert preview["reuse_phases"] == ["actions"] and preview["rerun_phases"] == ["summary"]
        with store._connection() as db:
            assert before_rows == [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in
                                   ("product_jobs", "runs", "product_job_plans", "product_job_artifacts", "events")]
        second = wait_job(jobs, jobs.revise("alpha", first["job_id"], 1, patch,
                                          "缩小纪要范围", "revision-two")["job_id"])
        assert second["revision"] == 2 and second["parent_job_id"] == first["job_id"]
        assert second["root_job_id"] == first["job_id"]
        assert second["run_id"] == first["run_id"] and second["summary_run_id"] != first["summary_run_id"]
        assert model.calls["extract_window"] == before_calls["extract_window"]
        assert model.calls["reconcile_actions"] == before_calls["reconcile_actions"]
        assert store.get_refactor_run("alpha", first["run_id"])["budget"] == before_budget
        assert store.get_proposal("alpha", first["run_id"]) == before_proposal
        actions = next(item for item in second["artifacts"] if item["phase"] == "actions")
        assert actions["reused_from_job_id"] == first["job_id"]
        assert actions["dependency_fingerprints"]["source"] == second["producer_plan"]["source_fingerprint"]
        assert jobs.revise("alpha", first["job_id"], 1, patch, "缩小纪要范围", "revision-two")["job_id"] == second["job_id"]
        with pytest.raises(Conflict, match="newer job revision"):
            jobs.revise("alpha", first["job_id"], 1, {"summary": "另一需求"}, "过期修改", "old-base")
        with pytest.raises(NotFound):
            jobs.revision_preview("beta", first["job_id"], 1, patch)


def test_action_revision_has_new_run_and_rejects_the_old_exact_approval(tmp_path):
    with runtime(tmp_path) as (store, meeting, _, flow, jobs):
        first = analyze(jobs, meeting)
        old = store.get_proposal("alpha", first["run_id"])
        flow.resume("alpha", first["run_id"], ApprovalRequest(proposal_hash=old["proposal_hash"],
            revision=old["revision"], decision="approve"))
        second = wait_job(jobs, jobs.revise("alpha", first["job_id"], 1,
            {"actions": "整理全部已确认行动，保留负责人及日期并等待独立审批。"}, "更新行动需求", "actions-two")["job_id"])
        assert second["summary_run_id"] == first["summary_run_id"]
        assert second["run_id"] != first["run_id"]
        current = store.get_proposal("alpha", second["run_id"])
        assert current["proposal_hash"] != old["proposal_hash"]
        assert current["status"] == "awaiting_approval"
        with pytest.raises(Conflict):
            flow.resume("alpha", second["run_id"], ApprovalRequest(proposal_hash=old["proposal_hash"],
                revision=old["revision"], decision="approve"))
        assert len(store.list_tasks("alpha")) == 1
        artifact = next(row for row in second["artifacts"] if row["phase"] == "actions")
        assert artifact["parent_run_id"] == first["run_id"] and artifact["reused_from_job_id"] is None


def test_reusing_an_executed_action_only_references_existing_tasks(tmp_path):
    with runtime(tmp_path) as (store, meeting, model, flow, jobs):
        first = analyze(jobs, meeting)
        proposal = store.get_proposal("alpha", first["run_id"])
        flow.resume("alpha", first["run_id"], ApprovalRequest(proposal_hash=proposal["proposal_hash"],
            revision=proposal["revision"], decision="approve"))
        before_calls = model.calls.copy()
        before_budget = store.get_refactor_run("alpha", first["run_id"])["budget"]
        second = wait_job(jobs, jobs.revise("alpha", first["job_id"], 1, {"summary": "列出最终决定。"},
            "调整纪要", "summary-after-approval")["job_id"])
        assert second["run_id"] == first["run_id"]
        assert second["delivery"]["readiness"] == "completed"
        assert model.calls["extract_window"] == before_calls["extract_window"]
        assert store.get_refactor_run("alpha", first["run_id"])["budget"] == before_budget
        assert len(store.list_tasks("alpha")) == 1


@pytest.mark.parametrize("change", ["source", "configuration"])
def test_source_or_configuration_change_invalidates_all_phase_reuse(tmp_path, change):
    with runtime(tmp_path) as (store, meeting, _, flow, jobs):
        first = analyze(jobs, meeting)
        if change == "source":
            with store._connection(write=True) as db:
                db.execute("UPDATE meetings SET transcript=? WHERE workspace_id=? AND meeting_id=?",
                           (SOURCE + "主持人：下一轮核验。", "alpha", meeting["meeting_id"]))
        else:
            flow.max_context_chars += 1
        preview = jobs.revision_preview("alpha", first["job_id"], 1, {"summary": first["requirements"]["summary"]})
        assert preview["reuse_phases"] == [] and preview["rerun_phases"] == ["summary", "actions"]
        assert preview["source_changed" if change == "source" else "config_changed"]
        assert jobs.get("alpha", first["job_id"])["delivery"]["readiness"] == "incomplete"
        second = wait_job(jobs, jobs.revise("alpha", first["job_id"], 1,
            {"summary": first["requirements"]["summary"]}, "更新输入版本", "new-input")["job_id"])
        assert second["run_id"] != first["run_id"]
        assert second["summary_run_id"] != first["summary_run_id"]


def test_unchanged_requirements_cannot_reset_a_run_budget(tmp_path):
    with runtime(tmp_path) as (_, meeting, _, _, jobs):
        first = analyze(jobs, meeting)
        with pytest.raises(Conflict) as error:
            jobs.revise("alpha", first["job_id"], 1, {"summary": first["requirements"]["summary"]},
                        "尝试重新开始", "unchanged")
        assert error.value.code == "job_revision_no_change"


def test_revision_plan_and_reused_artifact_lineage_survive_restart(tmp_path):
    with runtime(tmp_path) as (store, meeting, _, _, jobs):
        first = analyze(jobs, meeting)
        second = wait_job(jobs, jobs.revise("alpha", first["job_id"], 1,
            {"summary": "只列最终决定。"}, "第一次调整", "durable-revision-two")["job_id"])
        unchanged_budget = store.get_refactor_run("alpha", first["run_id"])["budget"]
    with runtime(tmp_path) as (store, _, model, _, jobs):
        restored = jobs.get("alpha", second["job_id"])
        assert restored["producer_plan"] == second["producer_plan"]
        assert restored["artifacts"] == second["artifacts"]
        assert not model.calls
        assert jobs.retry("alpha", second["job_id"])["run_id"] == first["run_id"]
        assert store.get_refactor_run("alpha", first["run_id"])["budget"] == unchanged_budget
        third = wait_job(jobs, jobs.revise("alpha", second["job_id"], 2,
            {"actions": "整理全部行动，保留截止时间。"}, "第二次调整", "durable-revision-three")["job_id"])
        assert third["revision"] == 3 and third["root_job_id"] == first["job_id"]
        assert third["parent_job_id"] == second["job_id"]
        assert third["summary_run_id"] == second["summary_run_id"]
        assert third["run_id"] != second["run_id"]
