"""Offline regressions for contracts exposed by L4, using real SQLite/Workflow.

The small scripted model supplies test input; these tests make no model-quality
claim and do not read the L4 results or acceptance gold facts.
"""

import pytest

from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Forbidden, Store
from meeting_agent.validation import validate_draft
from meeting_agent.workflow import Workflow

SOURCE = "主持人：确认小林整理测试记录，截止日期暂不确定。"
CONDITIONAL_SOURCE = "主持人：预算批准后，小林提交采购申请；预算尚未批准。"


def candidate(units, *, support="insufficient", due_raw=None, conditional=False):
    unit = units[0]
    identifier = unit["unit_id"]
    fields = {field: {"origin": "meeting_explicit", "support": "supported",
                      "supporting_evidence_ids": [identifier]}
              for field in ("title", "owner")}
    fields["due_date"] = {"origin": "meeting_explicit", "support": support,
                          "supporting_evidence_ids": [identifier] if due_raw else []}
    fields["condition"] = {"origin": "meeting_explicit", "support": support}
    fields["condition_status"] = {"origin": "meeting_explicit", "support": support}
    fields["duplicate_resolution"] = {"origin": "meeting_explicit", "support": support}
    raw = {"item_id": "nullable-item", "title": "整理测试记录", "owner": "小林",
           "source_action_quote": "整理测试记录", "due_date": None, "due_raw": due_raw,
           "due_date_ambiguous": bool(due_raw), "condition": None,
           "condition_status": "unknown", "duplicate_resolution": "unresolved",
           "field_support": fields, "evidence_ids": [identifier]}
    if conditional:
        raw.update(title="提交采购申请", source_action_quote="提交采购申请",
                   semantic_status="conditional", condition="预算批准", condition_status="unmet")
        fields["condition"] = {"origin": "meeting_explicit", "support": "supported",
                               "supporting_evidence_ids": [identifier]}
        fields.pop("condition_status")
    return resolve_model_draft({"actions": [raw]}, units)["actions"][0]


def prepared(tmp_path, *, conditional=False):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(
        title="Nullable regression", transcript=CONDITIONAL_SOURCE if conditional else SOURCE,
        meeting_date="2026-10-07", meeting_timezone="Asia/Shanghai"))
    run = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"],
        question="整理行动项", mode="actions"))[0]
    store.initialize_refactor_run("local", run["run_id"], {"task_type": "targeted_actions"},
                                  {"model_calls": 2, "content_repairs": 1})
    chunks = [chunk.model_copy(update={"workspace_id": "local", "source_revision": meeting["source_revision"]})
              for chunk in store.get_chunks("local", meeting["meeting_id"])]
    units = build_evidence_units(chunks, max_unit_chars=400)
    store.register_run_evidence("local", run["run_id"], chunks, units)
    options = {"evidence_units": units, "workspace_id": "local", "meeting_id": meeting["meeting_id"],
               "source_revision": meeting["source_revision"], "transcript": meeting["transcript"],
               "meeting_date": meeting["meeting_date"], "meeting_timezone": meeting["meeting_timezone"],
               "strict_semantics": True, "mode": "actions"}
    return store, run, chunks, units, options


def approve_and_execute(store, run, proposal):
    store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve",
                          revision=proposal["revision"], actor_id="service:test")
    return store.execute_proposal("local", run["run_id"], proposal["proposal_hash"],
                                  revision=proposal["revision"], actor_id="service:test")


@pytest.mark.parametrize("support", ["insufficient", "ambiguous"])
@pytest.mark.parametrize("due_raw", [None, "截止日期暂不确定"])
def test_unknown_nullable_fields_and_control_defaults_survive_sqlite_execution(tmp_path, support, due_raw):
    store, run, chunks, units, options = prepared(tmp_path)
    action = candidate(units, support=support, due_raw=due_raw)
    assert validate_draft({"actions": [action]}, chunks, **options) == []
    proposal = store.save_versioned_proposal("local", run["run_id"], [action])
    assert store.list_tasks("local") == []
    task = approve_and_execute(store, run, proposal)[0]
    assert task["due_date"] is None and task["condition"] is None
    assert task["field_support"]["due_date"]["support"] == support
    assert task["field_support"]["condition"]["support"] == support
    assert task["field_support"]["duplicate_resolution"]["support"] == support
    assert task["condition_status"] == "unknown" and task["duplicate_resolution"] == "unresolved"


@pytest.mark.parametrize("field,value", [("owner", "小林"), ("due_date", "2026-10-16"), ("condition", "预算批准")])
@pytest.mark.parametrize("support", ["insufficient", "ambiguous", "contradicted"])
def test_concrete_unsupported_fields_still_block_publication(tmp_path, field, value, support):
    store, run, chunks, units, options = prepared(tmp_path)
    action = candidate(units)
    action[field] = value
    action["field_support"][field]["support"] = support
    errors = validate_draft({"actions": [action]}, chunks, **options)
    assert f"actions[0].field_support.{field}.{support}" in errors
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])
    assert store.get_proposal("local", run["run_id"]) is None


@pytest.mark.parametrize("patch,error", [
    ({"support": "supported"}, "supporting_evidence_missing"),
    ({"supporting_evidence_ids": ["eu_not_authorized"]}, "evidence_id_not_in_context"),
    ({"origin": "human_override", "human_change_event_id": "forged"}, "human_event_not_authorized"),
])
def test_nullable_values_do_not_bypass_provenance_checks(tmp_path, patch, error):
    store, run, chunks, units, options = prepared(tmp_path)
    action = candidate(units)
    action["field_support"]["due_date"].update(patch)
    assert f"actions[0].field_support.due_date.{error}" in validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])


def test_null_human_change_still_requires_exact_item_field_value_binding(tmp_path):
    _, _, chunks, units, options = prepared(tmp_path)
    action = candidate(units)
    action["field_support"]["due_date"] = {"origin": "human_override", "support": "supported",
                                            "human_change_event_id": "authorized"}
    options.update(authorized_human_event_ids={"authorized"}, authorized_human_changes={
        "authorized": {"item_id": action["item_id"], "field": "due_date", "value": "2026-10-16"}})
    assert "actions[0].field_support.due_date.human_event_binding_mismatch" in validate_draft(
        {"actions": [action]}, chunks, **options)
    options["authorized_human_changes"]["authorized"]["value"] = None
    assert validate_draft({"actions": [action]}, chunks, **options) == []


def test_unknown_owner_still_requires_clarification_before_publication(tmp_path):
    store, run, chunks, units, options = prepared(tmp_path)
    action = candidate(units)
    action["owner"] = None
    action["field_support"]["owner"] = {"origin": "meeting_explicit", "support": "insufficient"}
    assert "actions[0].owner_missing_requires_clarification" in validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])


def test_default_duplicate_state_cannot_be_promoted_without_human_event(tmp_path):
    store, run, chunks, units, options = prepared(tmp_path)
    action = candidate(units)
    action["duplicate_resolution"] = "confirmed_distinct"
    action["field_support"]["duplicate_resolution"] = {
        "origin": "meeting_explicit", "support": "supported", "supporting_evidence_ids": [units[0]["unit_id"]]}
    assert "actions[0].duplicate_confirmation_not_authorized" in validate_draft({"actions": [action]}, chunks, **options)
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])
    action = candidate(units)
    proposal = store.save_versioned_proposal("local", run["run_id"], [action])
    edited = store.edit_proposal("local", run["run_id"], base_revision=proposal["revision"],
        base_hash=proposal["proposal_hash"], patches={action["item_id"]: {"duplicate_resolution": "confirmed_distinct"}},
        reason="Human confirms separate work", idempotency_key="distinct", actor_id="service:test")
    task = approve_and_execute(store, run, edited)[0]
    assert task["duplicate_resolution"] == "confirmed_distinct"
    assert task["field_support"]["duplicate_resolution"]["human_change_event_id"]


@pytest.mark.parametrize("support", [None, "insufficient", "supported"])
def test_fulfilled_condition_still_requires_evidence_or_human_change(tmp_path, support):
    store, run, _, units, _ = prepared(tmp_path, conditional=True)
    action = candidate(units, conditional=True)
    action["condition_status"] = "fulfilled"
    if support:
        action["field_support"]["condition_status"] = {"origin": "meeting_explicit", "support": support}
    with pytest.raises(Forbidden):
        store.save_versioned_proposal("local", run["run_id"], [action])
    assert store.get_proposal("local", run["run_id"]) is None


class NullableModel(FakeModel):
    def __init__(self):
        self.stages = []

    def complete(self, stage, payload):
        self.stages.append(stage)
        if stage in {"extract_window", "draft"}:
            units = payload.get("evidence_units") or build_evidence_units(payload["evidence"], max_unit_chars=400)
            return {"actions": [candidate(units, due_raw="截止日期暂不确定")]}, {
                "provider": "scripted", "requests": 0}
        return super().complete(stage, payload)


@pytest.mark.parametrize("task_type", ["targeted_actions", "full_actions"])
def test_workflow_does_not_fail_proposal_after_valid_review_of_unknown_deadline(tmp_path, task_type):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="Unknown deadline", transcript=SOURCE,
        meeting_date="2026-10-07", meeting_timezone="Asia/Shanghai"))
    model = NullableModel()
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite", refactor_enabled=True)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理测试记录相关行动",
            mode="actions", task_type=task_type))
        assert run["status"] == "awaiting_approval", run
        assert run["result"]["validation_errors"] == []
        assert run["result"]["budget"]["content_repairs"]["used"] == 0
        proposal = store.get_proposal("local", run["run_id"])
        assert proposal["actions"][0]["due_date"] is None
        assert proposal["actions"][0]["field_support"]["due_date"]["support"] == "insufficient"
        assert store.list_tasks("local") == []
        assert approve_and_execute(store, run, proposal)[0]["due_date"] is None
    finally:
        flow.close()
