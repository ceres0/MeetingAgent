"""Conservative handling of information gaps and source-grounded reconciliation.

Scripted replies test the wire/storage contract; they do not claim a model
learned to repair conditions or that real-model quality has improved.
"""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import DeepSeekModel, FakeModel, validate_action_reconciliation
from meeting_agent.schemas import MeetingInput, ModelActionReconciliation, RunRequest
from meeting_agent.storage import Conflict, Forbidden, Store
from meeting_agent.validation import validate_draft

SOURCE = "协调人：预算获批后，李青提交设备申请。当前是否获批尚未说明。\n协调人：确定完成交接记录，负责人和期限待定。"


def prepared(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="交接工作", transcript=SOURCE,
        meeting_date="2026-11-02", meeting_timezone="Asia/Shanghai"))
    run = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理行动",
        mode="actions"))[0]
    store.initialize_refactor_run("local", run["run_id"], {"task_type": "targeted_actions"}, {"model_calls": 4})
    chunks = [chunk.model_copy(update={"workspace_id": "local", "source_revision": meeting["source_revision"]})
              for chunk in store.get_chunks("local", meeting["meeting_id"])]
    units = build_evidence_units(chunks, max_unit_chars=400)
    store.register_run_evidence("local", run["run_id"], chunks, units)
    options = {"mode": "actions", "strict_semantics": True, "workspace_id": "local",
        "meeting_id": meeting["meeting_id"], "source_revision": meeting["source_revision"],
        "transcript": meeting["transcript"], "meeting_date": meeting["meeting_date"],
        "meeting_timezone": meeting["meeting_timezone"], "evidence_units": units}
    return store, run, chunks, units, options


def wire_action(units, *, information_gap=False, support="insufficient"):
    unit = next(item for item in units if ("交接记录" if information_gap else "设备申请") in item["quote"])
    field_support = {"title": {"supporting_evidence_ids": [unit["unit_id"]]}}
    absent = {"origin": "meeting_inferred", "support": support, "derivation": None}
    if information_gap:
        field_support.update({field: deepcopy(absent) for field in ("owner", "due_date", "condition", "condition_status", "duplicate_resolution")})
    else:
        field_support["owner"] = {"supporting_evidence_ids": [unit["unit_id"]]}
        field_support["condition"] = {"supporting_evidence_ids": [unit["unit_id"]], "raw_value": "预算获批后"}
        field_support.update({field: deepcopy(absent) for field in ("due_date", "condition_status", "duplicate_resolution")})
    return {"item_id": "handoff" if information_gap else "application", "title": "完成交接记录" if information_gap else "提交设备申请",
        "source_action_quote": "完成交接记录" if information_gap else "提交设备申请",
        "owner": None if information_gap else "李青", "due_date": None,
        "condition": None if information_gap else "预算获批", "condition_status": "unknown",
        "semantic_status": "confirmed" if information_gap else "conditional",
        "field_support": field_support, "evidence_ids": [unit["unit_id"]]}


def materialize(wire, units):
    return resolve_model_draft({"actions": [wire]}, units)["actions"][0]


def approve_execute(store, run, proposal):
    store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve",
                          revision=proposal["revision"], actor_id="test-user")
    return store.execute_proposal("local", run["run_id"], proposal["proposal_hash"],
                                  revision=proposal["revision"], actor_id="test-user")


@pytest.mark.parametrize("support", ["insufficient", "ambiguous"])
def test_real_condition_with_unknown_fulfillment_stays_blocked_after_approval(tmp_path, support):
    store, run, chunks, units, options = prepared(tmp_path)
    action = materialize(wire_action(units, support=support), units)
    assert validate_draft({"actions": [action]}, chunks, **options) == []
    proposal = store.save_versioned_proposal("local", run["run_id"], [action])
    assert proposal["actions"][0]["condition_status"] == "unknown"
    tasks = approve_execute(store, run, proposal)
    assert len(tasks) == 1 and tasks[0]["status"] == "blocked_condition"
    assert tasks[0]["condition"] == "预算获批"
    assert tasks[0]["condition_status"] == "unknown"
    assert tasks[0]["field_support"]["condition_status"]["support"] == support


def test_information_gap_does_not_change_confirmed_commitment_or_authorize_missing_owner(tmp_path):
    store, run, chunks, units, options = prepared(tmp_path)
    action = materialize(wire_action(units, information_gap=True), units)
    assert validate_draft({"actions": [action]}, chunks, **options) == ["actions[0].owner_missing_requires_clarification"]
    old = store.save_versioned_proposal("local", run["run_id"], [action], allow_review=True)
    assert old["status"] == "needs_review"
    assert old["actions"][0]["condition"] is None and old["actions"][0]["semantic_status"] == "confirmed"
    with pytest.raises(Conflict):
        approve_execute(store, run, old)
    revised = store.edit_proposal("local", run["run_id"], base_revision=old["revision"], base_hash=old["proposal_hash"],
        patches={"handoff": {"owner": "陈溪"}}, reason="会后排班由用户确认", idempotency_key="assign-owner", actor_id="test-user")
    assert revised["revision"] == 2 and revised["proposal_hash"] != old["proposal_hash"]
    assert revised["actions"][0]["condition"] is None
    assert revised["actions"][0]["citations"] == old["actions"][0]["citations"]
    assert store.list_tasks("local") == []
    task = approve_execute(store, run, revised)[0]
    assert task["status"] == "open" and task["owner"] == "陈溪"
    assert task["field_support"]["owner"]["origin"] == "human_override"


@pytest.mark.parametrize("field,value", [("condition_status", "fulfilled"), ("condition_status", "waived_by_human"),
                                         ("condition_status", "unmet"), ("due_date", "2026-11-08")])
def test_unknown_defaults_cannot_upgrade_to_unsupported_concrete_facts(tmp_path, field, value):
    store, run, chunks, units, options = prepared(tmp_path)
    action = materialize(wire_action(units), units)
    action[field] = value
    assert validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])
    assert store.list_tasks("local") == []


@pytest.mark.parametrize("patch", [
    {"supporting_evidence_ids": ["outside-source"]},
    {"contradicting_evidence_ids": ["outside-source"]},
    {"origin": "human_override", "human_change_event_id": "forged"},
    {"support": "supported"},
    {"support": "contradicted"},
])
def test_unknown_condition_status_retains_all_provenance_and_contradiction_checks(tmp_path, patch):
    store, run, chunks, units, options = prepared(tmp_path)
    action = materialize(wire_action(units), units)
    action["field_support"]["condition_status"].update(patch)
    assert validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])


def test_real_condition_and_its_literal_anchor_cannot_be_silently_removed_or_invented(tmp_path):
    store, run, chunks, units, options = prepared(tmp_path)
    action = materialize(wire_action(units), units)
    action["field_support"]["condition"]["raw_value"] = "预算已获批准"
    assert "actions[0].condition_source_quote_not_in_own_evidence" in validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])
    assert action["condition"] == "预算获批" and action["condition_status"] == "unknown"


def reconciliation_payload(tmp_path):
    _, _, _, units, _ = prepared(tmp_path)
    first = wire_action(units)
    second = {**deepcopy(first), "item_id": "same-application"}
    retained = {"candidate_id": "application", "disposition": "retained", "target_item_id": "application",
                "evidence_ids": first["evidence_ids"], "reason": "保留同一申请的完整承诺。"}
    merged = {"candidate_id": "same-application", "disposition": "merged", "target_item_id": "application",
              "evidence_ids": first["evidence_ids"], "reason": "同一句同一申请的重叠窗口重复。"}
    payload = {"question": "整理行动", "mode": "actions", "evidence_units": units,
               "candidates": [materialize(item, units) for item in (first, second)]}
    return payload, {"actions": [first], "uncertainties": [], "dispositions": [retained, merged]}


class Responses:
    def __init__(self, *values):
        self.values = iter(values)
        self.messages = []

    def invoke(self, messages):
        self.messages.append(messages)
        return SimpleNamespace(content=json.dumps(next(self.values), ensure_ascii=False),
                               usage_metadata={}, response_metadata={"finish_reason": "stop"})


def test_real_provider_materializes_reconciliation_with_required_disposition_ledger(tmp_path):
    payload, data = reconciliation_payload(tmp_path)
    client = Responses(data)
    model = DeepSeekModel(Settings(_env_file=None), client=client)
    result, usage = model.complete("reconcile_actions", payload)
    assert len(result["actions"]) == 1
    assert result["dispositions"] == data["dispositions"]
    assert result["actions"][0]["citations"][0]["quote"] in SOURCE
    assert "evidence_ids" not in result["actions"][0]
    schema = json.loads(client.messages[0][0].content.split("JSON schema:\n", 1)[1])
    assert schema["title"] == "ModelActionReconciliation"
    assert "dispositions" in schema["required"]
    assert usage["schema_retries"] == 0


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "foreign_candidate", "foreign_target", "foreign_evidence", "duplicate_evidence", "retained_without_output", "cancel_with_target", "merged_but_still_output"])
def test_candidate_accounting_cannot_be_laundered_by_relation_ids(tmp_path, invalid):
    payload, data = reconciliation_payload(tmp_path)
    if invalid == "missing":
        data["dispositions"].pop()
        data["actions"][0]["related_item_ids"] = ["same-application"]
    elif invalid == "duplicate":
        data["dispositions"].append(deepcopy(data["dispositions"][0]))
    elif invalid == "foreign_candidate":
        data["dispositions"][1]["candidate_id"] = "never-input"
    elif invalid == "foreign_target":
        data["dispositions"][1]["target_item_id"] = "never-output"
    elif invalid == "foreign_evidence":
        data["dispositions"][1]["evidence_ids"] = ["not-in-batch"]
    elif invalid == "duplicate_evidence":
        data["dispositions"][1]["evidence_ids"] *= 2
    elif invalid == "retained_without_output":
        data["actions"] = []
    elif invalid == "cancel_with_target":
        data["dispositions"][1]["disposition"] = "cancelled"
    elif invalid == "merged_but_still_output":
        data["actions"].append({**deepcopy(data["actions"][0]), "item_id": "same-application"})
    with pytest.raises(ValueError, match="RECONCILIATION_"):
        validate_action_reconciliation(data, payload)


def test_empty_result_requires_explicit_source_bound_accounting_for_every_candidate(tmp_path):
    payload, data = reconciliation_payload(tmp_path)
    data["actions"] = []
    for entry in data["dispositions"]:
        entry.update(disposition="not_action", target_item_id=None, reason="离线示例：来源说明该项仅是背景，仍须另行语义审核。")
    validate_action_reconciliation(data, payload)
    assert ModelActionReconciliation.model_validate(data).actions == []
    # This is a structural acceptance only; no workflow publication or semantic
    # truth is implied by valid IDs and an asserted reason.
    del data["dispositions"]
    with pytest.raises(ValueError):
        ModelActionReconciliation.model_validate(data)


def test_fake_model_emits_lossless_retained_ledger_without_claiming_semantic_merge(tmp_path):
    payload, _ = reconciliation_payload(tmp_path)
    result, _ = FakeModel().complete("reconcile_actions", payload)
    assert [item["item_id"] for item in result["actions"]] == [item["item_id"] for item in payload["candidates"]]
    assert {item["disposition"] for item in result["dispositions"]} == {"retained"}
    assert all(item["evidence_ids"] for item in result["dispositions"])
