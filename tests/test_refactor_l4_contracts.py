"""Offline regressions for generic contract mismatches observed during L4.

These tests exercise actual workflow/storage and provider validation. Scripted
responses are plumbing evidence, never real-model quality measurements.
"""

import json
from copy import deepcopy
from types import SimpleNamespace
from typing import get_args

import pytest

from meeting_agent.config import Settings
from meeting_agent.full_scan import fingerprint
from meeting_agent.provider import REFACTOR_CONTRACT_VERSION, DeepSeekModel, FakeModel
from meeting_agent.review_anchors import _ASSERTION_CODES, _QUESTION_CODES, validate_review_anchors
from meeting_agent.schemas import MeetingInput, ReviewIssue, RunRequest
from meeting_agent.storage import Conflict, Store
from meeting_agent.workflow import Workflow

NEW_ASSERTION_CODES = ("negation", "condition", "date_derivation", "cancelled_action", "field_provenance")


def review_payload():
    return {"question": "何时整理清单？", "draft": {"answer": [{"text": "清单于下周五（2026-10-16）整理。"}],
             "actions": []}, "response": {"kind": "answer"},
             "evidence": [{"text": "证据中独有的文字，不是回答内容。"}]}


@pytest.mark.parametrize("code", NEW_ASSERTION_CODES)
def test_new_review_codes_still_require_exact_output_anchors(code):
    payload = review_payload()
    issue = {"code": code, "detail": "离线协议测试", "claim_index": 0,
             "assertion_quote": "2026-10-16"}
    assert validate_review_anchors({"assessment": "incomplete", "issues": [issue]}, payload) is None
    for quote in (None, "证据中独有的文字", "不存在的输出"):
        with pytest.raises(ValueError, match="REVIEW_ANCHOR_INVALID"):
            validate_review_anchors({"issues": [{**issue, "assertion_quote": quote}]}, payload)
    payload["draft"]["answer"].append({"text": "其他独立回答。"})
    with pytest.raises(ValueError, match="REVIEW_ANCHOR_INVALID"):
        validate_review_anchors({"issues": [{**issue, "claim_index": 1}]}, payload)


def test_anchor_classifier_covers_exactly_schema_issue_codes():
    assert _QUESTION_CODES | _ASSERTION_CODES == set(get_args(ReviewIssue.model_fields["code"].annotation))


def test_real_provider_accepts_new_date_issue_without_protocol_retry():
    calls = []
    issue = {"assessment": "incomplete", "rationale": "离线格式测试", "missing_aspects": [],
             "issues": [{"code": "date_derivation", "detail": "核对日期解释", "claim_index": 0,
                         "assertion_quote": "2026-10-16"}]}

    class Client:
        def invoke(self, messages):
            calls.append(messages)
            return SimpleNamespace(content=json.dumps(issue), usage_metadata={}, response_metadata={})

    model = DeepSeekModel(Settings(_env_file=None), client=Client())
    output, usage = model.complete("review", {**review_payload(), "review_contract": "anchored-issues-v2"})
    assert output["issues"][0]["code"] == "date_derivation"
    assert len(calls) == 1 and usage["schema_retries"] == 0


class RecordingModel(FakeModel):
    review_all_replies = True

    def __init__(self, *, lose_candidates=False, lose_on_repair=False):
        self.calls = []
        self.lose_candidates, self.lose_on_repair = lose_candidates, lose_on_repair

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        output, usage = super().complete(stage, payload)
        if stage == "reconcile_actions" and (self.lose_candidates or (self.lose_on_repair and payload.get("repair_round"))):
            output["actions"] = []
            # Omit both the action and its disposition to simulate unexplained
            # loss under the current ledger contract, not an invalid target.
            output["dispositions"] = []
        if self.lose_on_repair and stage == "review_batch":
            output.update(assessment="incomplete", missing_aspects=["离线返修触发"])
        return output, usage


def flow_setup(tmp_path, *, enabled=True, model=None, meeting_date="2026-10-07"):
    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title="独立合同测试",
        transcript="行动：整理清单；负责人：小林；截止：2026-10-16。",
        meeting_date=meeting_date, meeting_timezone="Asia/Shanghai"))
    model = model or RecordingModel()
    flow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=enabled)
    return store, meeting, model, flow


@pytest.mark.parametrize("mode,scope,stage", [
    ("qa", "targeted", "review"), ("actions", "targeted", "review_batch"),
    ("actions", "full", "review_batch"),
])
@pytest.mark.parametrize("meeting_date", ["2026-10-07", None])
def test_new_review_receives_same_calendar_context_as_generation(tmp_path, mode, scope, stage, meeting_date):
    store, meeting, model, flow = flow_setup(tmp_path, meeting_date=meeting_date)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
            question="整理清单", mode=mode, scope=scope))
        assert run["status"] in {"completed", "awaiting_approval"}, run
        reviews = [payload for name, payload in model.calls if name == stage]
        generations = [payload for name, payload in model.calls if name in {"draft", "extract_window", "reconcile_actions"}]
        assert reviews and generations
        for payload in reviews + generations:
            assert payload["meeting_date"] == meeting_date
            assert payload["meeting_timezone"] == "Asia/Shanghai"
            assert payload["semantic_contract"] == "fields-v1"
        assert store.list_tasks("local") == []
    finally:
        flow.close()
        store.close()


def test_legacy_review_payload_keeps_original_contract(tmp_path):
    store, meeting, model, flow = flow_setup(tmp_path, enabled=False)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理清单"))
        assert run["status"] == "completed"
        payloads = [payload for stage, payload in model.calls if stage in {"draft", "review"}]
        assert len(payloads) == 2
        for payload in payloads:
            assert not {"meeting_date", "meeting_timezone", "semantic_contract"} & payload.keys()
        assert store.get_refactor_run("local", run["run_id"]) is None
    finally:
        flow.close()
        store.close()


@pytest.mark.parametrize("old_version", [None, "previous-contract"])
def test_refactor_contract_fingerprint_blocks_stale_stage_reuse(tmp_path, old_version):
    store, meeting, model, flow = flow_setup(tmp_path)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理清单"))
        metadata = store.get_refactor_run("local", run["run_id"])["metadata"]
        config = metadata["config_snapshot"]
        assert config["refactor_contract_version"] == REFACTOR_CONTRACT_VERSION
        assert metadata["config_fingerprint"] == fingerprint(config)
        state = flow._initial(store.get_run("local", run["run_id"]))
        state["config_snapshot"] = deepcopy(state["config_snapshot"])
        if old_version is None:
            state["config_snapshot"].pop("refactor_contract_version")
        else:
            state["config_snapshot"]["refactor_contract_version"] = old_version
        called = len(model.calls)
        with pytest.raises(Conflict, match="frozen refactor contract differs"):
            flow._durable_complete(state, "plan", {"question": "整理清单", "mode": "qa"})
        assert len(model.calls) == called
    finally:
        flow.close()
        store.close()


@pytest.mark.parametrize("during_repair", [False, True])
def test_reconciliation_loss_is_visible_and_cannot_reach_approval(tmp_path, during_repair):
    model = RecordingModel(lose_candidates=not during_repair, lose_on_repair=during_repair)
    store, meeting, _, flow = flow_setup(tmp_path, model=model)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
            question="全部行动", mode="actions", scope="full"))
        assert run["status"] == "needs_review", run
        assert run["result"]["terminal_reason"] == "unexplained_candidate_loss"
        assert not run["result"]["coverage"]["reconciliation_complete"]
        assert not run["result"]["coverage"]["review_complete"]
        missing = run["result"]["coverage"]["missing_candidate_ids"]
        assert len(missing) == 1
        windows = store.get_scan_windows("local", run["run_id"])
        assert missing == [windows[0]["result"]["actions"][0]["item_id"]]
        assert run["result"]["budget"]["content_repairs"]["used"] == int(during_repair)
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
        before = len(model.calls)
        assert flow.retry("local", run["run_id"])["status"] == "needs_review"
        assert len(model.calls) == before
    finally:
        flow.close()
        store.close()
