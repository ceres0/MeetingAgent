"""Human handoff acceptance on the real graph/SQLite; model responses are scripted."""

from copy import deepcopy

import pytest

from meeting_agent.provider import FakeModel
from meeting_agent.review_packets import ReviewResolutionRequest
from meeting_agent.schemas import ApprovalRequest, MeetingInput, ProposalEditRequest, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store
from meeting_agent.workflow import Workflow

SOURCE = "行动：整理测试记录；负责人：李明；截止：2026-10-20。\n行动：更新操作指南；负责人：王芳。"


class DisputedModel(FakeModel):
    def __init__(self, *, corrupt_source=False, contested_owner=False):
        self.calls = []
        self.corrupt_source, self.contested_owner = corrupt_source, contested_owner

    def complete(self, stage, payload):
        self.calls.append(stage)
        if stage == "review_batch":
            action = payload["draft"]["actions"][0]
            return {"assessment": "incomplete", "missing_aspects": ["请人工核对任务边界"],
                "rationale": "受控语义争议，不证明模型判断正确。", "issues": [{
                    "code": "task_scope", "detail": "请核对是否独立交付目标", "item_id": action["item_id"],
                    "field_path": "title", "error_type": "content_error", "suggested_action": "clarify",
                    "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
                }]}, {"requests": 0, "fake": True}
        output, usage = super().complete(stage, payload)
        if stage in {"extract_window", "reconcile_actions"}:
            if self.corrupt_source:
                output["actions"][0]["citations"][0]["char_start"] += 1
            if self.contested_owner:
                output["actions"][0]["field_support"]["owner"]["support"] = "ambiguous"
        return output, usage


def rig(tmp_path, *, model=None, **options):
    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title="复核会议", transcript=SOURCE,
        meeting_date="2026-10-17", meeting_timezone="Asia/Shanghai"))
    model = model or DisputedModel()
    flow = Workflow(store, model, tmp_path / "checkpoint.db", **options)
    run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions",
        question="整理全部行动项", scope="full"))
    return store, model, flow, run


def resolution(packet, **changes):
    return ReviewResolutionRequest(packet_hash=packet["packet_hash"],
        selected_item_ids=changes.pop("selected_item_ids", [item["item_id"] for item in packet["actions"]]),
        source_reviewed=True, reason="会议组织者已逐项核对原文与争议", **changes)


def approve(flow, run, proposal):
    return flow.resume("local", run["run_id"], ApprovalRequest(decision="approve",
        proposal_hash=proposal["proposal_hash"], revision=proposal["revision"]))


def test_handoff_is_not_executable_then_resolves_and_approves_after_restart(tmp_path):
    store, model, flow, run = rig(tmp_path)
    assert run["status"] == "needs_review", run
    packet = run["result"]["review_packet"]
    assert packet["can_resolve"] and not run["result"]["can_request_approval"]
    assert not run["result"]["can_edit_proposal"]
    assert store.get_proposal("local", run["run_id"]) is None
    assert store.list_tasks("local") == []
    with pytest.raises(Conflict):
        flow.resume("local", run["run_id"], ApprovalRequest(decision="approve", proposal_hash=packet["packet_hash"]))
    request = resolution(packet, patches={packet["actions"][0]["item_id"]: {"owner": "项目负责人"}},
                         idempotency_key="resolve-once")
    budget = deepcopy(run["result"]["budget"])
    proposal = flow.resolve_review_packet("local", run["run_id"], request)
    assert proposal["status"] == "awaiting_approval"
    assert proposal["actions"][0]["field_support"]["owner"]["origin"] == "human_override"
    assert flow.resolve_review_packet("local", run["run_id"], request) == proposal
    assert store.list_tasks("local") == []
    calls = list(model.calls)
    flow.close()
    flow = Workflow(store, model, tmp_path / "checkpoint.db")
    try:
        recovered = flow.get("local", run["run_id"])
        assert recovered["status"] == "awaiting_approval"
        assert recovered["result"]["review_packet"]["status"] == "resolved"
        assert recovered["result"]["budget"] == budget
        assert model.calls == calls
        assert approve(flow, run, proposal)["status"] == "completed"
        assert approve(flow, run, proposal)["status"] == "completed"
        assert len(store.list_tasks("local")) == 2
        assert model.calls == calls
    finally:
        flow.close()


def test_selection_and_merge_account_for_every_candidate_and_old_hash_cannot_approve(tmp_path):
    store, _, flow, run = rig(tmp_path)
    try:
        packet = run["result"]["review_packet"]
        first, second = packet["actions"]
        proposal = flow.resolve_review_packet("local", run["run_id"], resolution(packet,
            selected_item_ids=[first["item_id"]], merged_into={second["item_id"]: first["item_id"]},
            patches={first["item_id"]: {"title": "整理测试记录并更新指南"}}))
        ledger = store.get_review_packet("local", run["run_id"])["resolution"]["dispositions"]
        assert [item["disposition"] for item in ledger] == ["retained", "merged"]
        edited = flow.edit_proposal("local", run["run_id"], ProposalEditRequest(
            base_revision=1, base_hash=proposal["proposal_hash"], reason="另行确认负责人",
            patches={first["item_id"]: {"owner": "会议负责人"}}))
        with pytest.raises(Conflict):
            approve(flow, run, proposal)
        assert approve(flow, run, edited)["status"] == "completed"
        assert len(store.list_tasks("local")) == 1
        # Re-extracting either merged source phrase links back to the approved
        # task instead of recreating a discarded member under another run.
        next_flow = Workflow(store, FakeModel(), tmp_path / "second-checkpoint.db")
        try:
            repeated = next_flow.start("local", RunRequest(meeting_id=run["meeting_id"], mode="actions",
                scope="full", question="再次整理全部行动项"))
            repeated_proposal = store.get_proposal("local", repeated["run_id"])
            assert approve(next_flow, repeated, repeated_proposal)["status"] == "completed"
            assert len(store.list_tasks("local")) == 1
        finally:
            next_flow.close()
    finally:
        flow.close()


def test_ambiguous_owner_requires_explicit_correction_even_for_same_value(tmp_path):
    store, _, flow, run = rig(tmp_path, model=DisputedModel(contested_owner=True))
    try:
        packet = run["result"]["review_packet"]
        with pytest.raises(Forbidden):
            flow.resolve_review_packet("local", run["run_id"], resolution(packet))
        assert store.get_proposal("local", run["run_id"]) is None
        patches = {item["item_id"]: {"owner": item["owner"]} for item in packet["actions"]}
        proposal = flow.resolve_review_packet("local", run["run_id"], resolution(packet, patches=patches))
        assert proposal["status"] == "awaiting_approval"
    finally:
        flow.close()


def test_hard_source_errors_never_reach_a_resolvable_handoff(tmp_path):
    store, _, flow, run = rig(tmp_path, model=DisputedModel(corrupt_source=True))
    try:
        assert run["status"] == "failed"
        assert "review_packet" not in run["result"]
        with pytest.raises(NotFound):
            store.get_review_packet("local", run["run_id"])
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_partial_scan_cannot_be_promoted_to_full_proposal(tmp_path):
    store, _, flow, run = rig(tmp_path, scan_window_chars=20, max_scan_windows=1)
    try:
        assert run["status"] == "incomplete"
        packet = run["result"]["review_packet"]
        assert not packet["can_resolve"] and packet["blocked_reason"] == "source_scan_incomplete"
        with pytest.raises(Conflict):
            flow.resolve_review_packet("local", run["run_id"], resolution(packet))
        assert store.get_proposal("local", run["run_id"]) is None
    finally:
        flow.close()


def test_resolution_cas_scope_and_business_commit_checkpoint_gap(tmp_path, monkeypatch):
    store, model, flow, run = rig(tmp_path)
    packet = run["result"]["review_packet"]
    request = resolution(packet, idempotency_key="persisted-resolution")
    with pytest.raises(NotFound):
        store.get_review_packet("other", run["run_id"])
    with pytest.raises(Conflict):
        flow.resolve_review_packet("local", run["run_id"], request.model_copy(update={"packet_hash": "0" * 64}))
    original = flow.graph.update_state

    def crash(*args, **kwargs):
        raise RuntimeError("simulated checkpoint failure after business commit")

    monkeypatch.setattr(flow.graph, "update_state", crash)
    with pytest.raises(RuntimeError):
        flow.resolve_review_packet("local", run["run_id"], request)
    assert store.get_review_packet("local", run["run_id"])["status"] == "resolved"
    monkeypatch.setattr(flow.graph, "update_state", original)
    flow.close()
    flow = Workflow(store, model, tmp_path / "checkpoint.db")
    try:
        assert flow.get("local", run["run_id"])["status"] == "awaiting_approval"
        proposal = flow.resolve_review_packet("local", run["run_id"], request)
        assert approve(flow, run, proposal)["status"] == "completed"
        assert len(store.list_tasks("local")) == 2
        with pytest.raises(Conflict):
            flow.resolve_review_packet("local", run["run_id"], request.model_copy(update={"reason": "changed"}))
    finally:
        flow.close()


def test_all_candidates_excluded_produces_signed_no_action_receipt_without_execution(tmp_path):
    store, model, flow, run = rig(tmp_path)
    try:
        packet = run["result"]["review_packet"]
        calls = list(model.calls)
        receipt = flow.resolve_review_packet("local", run["run_id"], resolution(packet, selected_item_ids=[]))
        assert receipt["status"] == "no_actions" and receipt["actions"] == []
        current = flow.get("local", run["run_id"])
        assert current["status"] == "completed"
        assert not current["result"]["can_request_approval"]
        assert current["result"]["human_review_resolution"]["source_reviewed"]
        assert all(item["disposition"] == "excluded" for item in current["result"]["review_packet"]["resolution"]["dispositions"])
        assert store.list_tasks("local") == [] and model.calls == calls
        with pytest.raises(Conflict):
            approve(flow, run, receipt)
    finally:
        flow.close()


def test_title_correction_before_first_proposal_keeps_original_source_identity(tmp_path):
    store, _, flow, run = rig(tmp_path)
    try:
        packet = run["result"]["review_packet"]
        first = packet["actions"][0]
        assert first["source_action_quote"] is None
        proposal = flow.resolve_review_packet("local", run["run_id"], resolution(packet,
            patches={first["item_id"]: {"title": "整理并归档测试记录"}}))
        assert proposal["source_relations"][first["item_id"]]["identity_origin"] == "meeting_source_anchor"
        assert approve(flow, run, proposal)["status"] == "completed"
        assert len(store.list_tasks("local")) == 2
        assert not any(task["already_created"] for task in store.list_tasks("local"))
    finally:
        flow.close()


def test_review_packet_api_is_scoped_validates_payload_and_requires_separate_approval(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from meeting_agent.api import create_app
    from meeting_agent.config import Settings

    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path / "api",
        specialist_review_enabled=False, retrieval_mode="bm25", jev_mode="off",
        api_tokens={"alpha": "alpha-packet-test-key-0123456789", "beta": "beta-packet-test-key-01234567890"})
    auth = {"X-API-Key": "alpha-packet-test-key-0123456789"}
    other = {"X-API-Key": "beta-packet-test-key-01234567890"}
    with TestClient(create_app(settings, DisputedModel())) as client:
        meeting = client.post("/v1/meetings", headers=auth, json={"title": "人工复核", "transcript": SOURCE}).json()
        run = client.post("/v1/runs", headers=auth, json={"meeting_id": meeting["meeting_id"],
            "mode": "actions", "scope": "full", "question": "整理全部行动项"}).json()
        path = f"/v1/runs/{run['run_id']}/review-packet"
        assert client.get(path, headers=other).status_code == 404
        packet = client.get(path, headers=auth).json()
        payload = resolution(packet).model_dump(mode="json")
        assert client.post(path + "/resolutions", headers=auth, json={**payload, "source_reviewed": False}).status_code == 422
        assert client.post(path + "/resolutions", headers=other, json=payload).status_code == 404
        published = client.post(path + "/resolutions", headers=auth, json=payload)
        assert published.status_code == 201, published.text
        proposal = published.json()
        assert client.get("/v1/tasks", headers=auth).json() == []
        assert client.get(f"/v1/runs/{run['run_id']}", headers=auth).json()["status"] == "awaiting_approval"
        done = client.post(f"/v1/runs/{run['run_id']}/approval", headers=auth, json={
            "proposal_hash": proposal["proposal_hash"], "revision": 1, "decision": "approve"})
        assert done.status_code == 200 and done.json()["status"] == "completed"
        assert len(client.get("/v1/tasks", headers=auth).json()) == 2


@pytest.mark.parametrize("same_title", [False, True])
def test_merge_does_not_rewrite_existing_tasks_or_lose_retained_source_alias(tmp_path, same_title):
    store = Store(tmp_path / "merge.db")
    transcript = SOURCE if not same_title else SOURCE.replace("更新操作指南", "整理测试记录")
    meeting = store.create_meeting("local", MeetingInput(title="人工归并", transcript=transcript))
    # In one branch existing tasks must remain independent; in the other a new
    # merged task must recognize both original source identities on replay.
    prior = Workflow(store, FakeModel(), tmp_path / "prior.db")
    current = Workflow(store, DisputedModel(), tmp_path / "current.db")
    try:
        if not same_title:
            original = prior.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", scope="full", question="初次整理"))
            assert approve(prior, original, store.get_proposal("local", original["run_id"]))["status"] == "completed"
        run = current.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", scope="full", question="人工归并核对"))
        packet = run["result"]["review_packet"]
        first, second = packet["actions"]
        proposal = current.resolve_review_packet("local", run["run_id"], resolution(packet,
            selected_item_ids=[first["item_id"]], merged_into={second["item_id"]: first["item_id"]},
            patches={first["item_id"]: {"title": "共同整理并归档资料"}}))
        done = approve(current, run, proposal)
        if not same_title:
            assert done["status"] == "needs_review"
            assert len(store.list_tasks("local")) == 2
            assert done["result"]["tasks"][0]["reason"] == "human_merge_requires_existing_task_review"
        else:
            assert done["status"] == "completed" and len(store.list_tasks("local")) == 1
            repeated = prior.start("local", RunRequest(meeting_id=meeting["meeting_id"], mode="actions", scope="full", question="重新逐项提取"))
            assert approve(prior, repeated, store.get_proposal("local", repeated["run_id"]))["status"] == "completed"
            assert len(store.list_tasks("local")) == 1
    finally:
        prior.close()
        current.close()
