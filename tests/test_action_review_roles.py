"""Offline adapter contracts for reviewer roles, not evidence of judge accuracy."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.prompts import ACTION_REVIEW_ROLE_PROMPT
from meeting_agent.provider import DeepSeekModel, ModelError
from meeting_agent.validation import validate_draft


class Replies:
    def __init__(self, *values):
        self.values = iter(values)
        self.messages = []

    def invoke(self, messages):
        self.messages.append([message.content for message in messages])
        return SimpleNamespace(content=json.dumps(next(self.values), ensure_ascii=False),
                               usage_metadata={}, response_metadata={"finish_reason": "stop"})


def _model(client):
    return DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)


def _payload():
    lines = ["主持人：先前方案作废，确定由林舟提交交接单。\n",
             "林舟：交接单于2026-11-09提交，预算批准后才能发送；目前预算情况未知。"]
    chunks, offset = [], 0
    for index, line in enumerate(lines):
        chunks.append({"chunk_id": f"source-{index}", "meeting_id": "meeting", "workspace_id": "local",
            "source_revision": "frozen-source", "ordinal": index, "text": line, "char_start": offset,
            "char_end": offset + len(line), "line_start": index + 1, "line_end": index + 1})
        offset += len(line)
    units = build_evidence_units(chunks, max_unit_chars=400)
    first, second = [unit["unit_id"] for unit in units]
    action = resolve_model_draft({"actions": [{"item_id": "current", "title": "提交交接单",
        "source_action_quote": "提交交接单", "owner": "林舟", "due_date": "2026-11-09",
        "semantic_status": "conditional", "condition": "预算批准", "condition_status": "unknown",
        "related_item_ids": ["historical"], "supersedes_item_ids": ["historical"], "relation_type": "supersedes",
        "evidence_ids": [first, second], "field_support": {
            "title": {"supporting_evidence_ids": [first]}, "owner": {"supporting_evidence_ids": [first]},
            "due_date": {"supporting_evidence_ids": [second]},
            "condition": {"supporting_evidence_ids": [second], "raw_value": "预算批准后才能发送"},
            "condition_status": {"origin": "meeting_inferred", "support": "insufficient", "derivation": None},
        }}]}, units)["actions"][0]
    old = {**deepcopy(action), "item_id": "historical", "owner": "旧候选中的人名", "due_date": None,
           "related_item_ids": [], "supersedes_item_ids": [], "relation_type": None}
    old["field_support"]["owner"]["raw_value"] = "旧候选尚未修正的元数据"
    ledger = [
        {"candidate_id": "historical", "disposition": "superseded", "target_item_id": "current",
         "evidence_ids": [first], "reason": "原文取消先前方案并明确当前责任人。"},
        {"candidate_id": "current", "disposition": "retained", "target_item_id": "current",
         "evidence_ids": [first, second], "reason": "保留当前承诺和真实前置条件。"},
    ]
    return {"question": "整理最终交接行动并保留前置条件。", "mode": "actions", "semantic_contract": "fields-v1",
        "draft": {"actions": [action]}, "reconciliation_candidates": [old, deepcopy(action)],
        "reconciliation_actions": [deepcopy(action)], "dispositions": ledger,
        "evidence": chunks, "evidence_units": units}


def _options(payload):
    return {"mode": "actions", "strict_semantics": True, "workspace_id": "local", "meeting_id": "meeting",
            "source_revision": "frozen-source", "transcript": "".join(item["text"] for item in payload["evidence"]),
            "evidence_units": payload["evidence_units"]}


def _complete():
    return {"assessment": "complete", "missing_aspects": [], "rationale": "离线协议输入：当前字段与原文相符。", "issues": []}


def _issue(payload):
    return {"code": "unsupported_claim", "detail": "当前具体字段与直接原文不符。",
            "item_id": "current", "action_index": 0, "field_path": "owner", "error_type": "content_error",
            "evidence_ids": [payload["evidence_units"][0]["unit_id"]], "suggested_action": "repair"}


def test_adapter_preserves_historical_current_and_source_roles_without_rewriting():
    payload = _payload()
    frozen = deepcopy(payload)
    client = Replies(_complete())
    output, usage = _model(client).complete("review_batch", payload)
    assert output["assessment"] == "complete" and usage["schema_retries"] == 0
    assert payload == frozen
    delivered = json.loads(client.messages[0][1])
    assert delivered == frozen
    assert delivered["draft"]["actions"][0]["owner"] == "林舟"
    assert delivered["reconciliation_candidates"][0]["owner"] == "旧候选中的人名"
    assert delivered["dispositions"][0]["target_item_id"] == "current"
    assert delivered["draft"]["actions"][0]["related_item_ids"] == ["historical"]
    assert ACTION_REVIEW_ROLE_PROMPT in client.messages[0][0]


def test_short_identity_anchor_and_separate_field_evidence_remain_valid():
    payload = _payload()
    action = payload["draft"]["actions"][0]
    assert action["source_action_quote"] == "提交交接单"
    assert action["field_support"]["due_date"]["supporting_evidence_ids"] != action["field_support"]["title"]["supporting_evidence_ids"]
    assert action["condition_status"] == "unknown"
    assert validate_draft(payload["draft"], payload["evidence"], **_options(payload)) == []
    bad = deepcopy(payload["draft"])
    bad["actions"][0]["source_action_quote"] = "提交另一个不存在的材料"
    assert "actions[0].source_action_quote_not_in_own_evidence" in validate_draft(bad, payload["evidence"], **_options(payload))


def test_review_issue_cannot_target_historical_candidate_as_current_action():
    payload = _payload()
    issue = _issue(payload)
    issue.update(item_id="historical", action_index=None)
    invalid = {"assessment": "incomplete", "rationale": "历史输入不同", "issues": [issue]}
    client = Replies(invalid, invalid)
    with pytest.raises(ModelError) as error:
        _model(client).complete("review_batch", payload)
    assert error.value.code == "MODEL_SCHEMA_INVALID"
    assert {item["validation_code"] for item in error.value.usage["schema_diagnostics"]} == {"REVIEW_FIELD_ISSUE_UNANCHORED"}


def test_complete_with_unresolved_issues_still_fails_under_new_role_prompt():
    payload = _payload()
    invalid = {**_complete(), "issues": [_issue(payload)]}
    with pytest.raises(ModelError) as error:
        _model(Replies(invalid, invalid)).complete("review_batch", payload)
    assert {item["validation_code"] for item in error.value.usage["schema_diagnostics"]} == {"REVIEW_COMPLETE_HAS_UNRESOLVED_ISSUES"}


def test_mock_review_success_cannot_override_unsupported_concrete_current_fields():
    payload = _payload()
    payload["draft"]["actions"][0]["owner"] = "未在原文承担工作的人"
    output, _ = _model(Replies(_complete())).complete("review_batch", payload)
    assert output["assessment"] == "complete"  # A fallible judge's assertion.
    errors = validate_draft(payload["draft"], payload["evidence"], **_options(payload))
    assert "actions[0].owner_not_in_own_evidence" in errors
    payload = _payload()
    payload["draft"]["actions"][0]["condition_status"] = "fulfilled"
    errors = validate_draft(payload["draft"], payload["evidence"], **_options(payload))
    assert "actions[0].field_support.condition_status.insufficient" in errors


def test_disappeared_independent_action_uses_collection_issue_even_with_empty_draft():
    payload = _payload()
    payload["draft"]["actions"] = []
    issue = {"code": "missing_required", "detail": "原文明示的独立交付承诺未在最终清单体现。",
             "field_path": "actions", "item_id": None, "action_index": None, "claim_index": None,
             "error_type": "content_error", "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
             "suggested_action": "repair"}
    reply = {"assessment": "incomplete", "rationale": "保留真正遗漏的负例。", "issues": [issue]}
    output, usage = _model(Replies(reply)).complete("review_batch", payload)
    assert output["assessment"] == "incomplete" and usage["schema_retries"] == 0
    assert output["issues"][0]["field_path"] == "actions"


def test_role_clarification_does_not_allow_review_to_borrow_foreign_source_evidence():
    payload = _payload()
    issue = _issue(payload)
    issue["evidence_ids"] = ["foreign-evidence"]
    invalid = {"assessment": "incomplete", "rationale": "批次外来源", "issues": [issue]}
    with pytest.raises(ModelError) as error:
        _model(Replies(invalid, invalid)).complete("review_batch", payload)
    assert {item["validation_code"] for item in error.value.usage["schema_diagnostics"]} == {"REVIEW_EVIDENCE_OUTSIDE_BATCH"}
