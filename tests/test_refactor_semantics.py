"""Source fixtures and scripted contracts are offline checks, never L4 quality claims."""

import hashlib
import json
import re
import sqlite3
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.model_transport import TransportError
from meeting_agent.provider import DeepSeekModel, FakeModel, ModelError, model_attempt_hook
from meeting_agent.schemas import (
    Chunk,
    Draft,
    MeetingInput,
    ModelAction,
    RunRequest,
    TranscriptSegment,
)
from meeting_agent.semantic_dates import derive_due_date
from meeting_agent.validation import validate_draft

FIXTURES = json.loads((Path(__file__).parents[1] / "docs/refactor_plan/synthetic_meetings.json").read_text())["meetings"]


def fixture(identifier):
    return deepcopy(next(item for item in FIXTURES if item["id"] == identifier))


def sources(identifier, *, max_unit_chars=400):
    case = fixture(identifier)
    text = case["source_text"]
    revision = hashlib.sha256(text.encode()).hexdigest()
    chunks, start = [], 0
    for index, line in enumerate(text.splitlines(keepends=True)):
        chunks.append(Chunk(chunk_id=f"c{index}", meeting_id=identifier, workspace_id="local",
                            source_revision=revision, ordinal=index, text=line, char_start=start,
                            char_end=start + len(line), line_start=index + 1, line_end=index + 1))
        start += len(line)
    units = build_evidence_units(chunks, max_unit_chars=max_unit_chars)
    return case, chunks, units, {"workspace_id": "local", "meeting_id": identifier,
                               "source_revision": revision, "transcript": text, "evidence_units": units,
                               "meeting_date": case["meeting_datetime"][:10],
                               "meeting_timezone": case["meeting_timezone"]}


def action_from(units, *, title, owner, due_date=None, indices=(0,), **extra):
    identifiers = [units[index]["unit_id"] for index in indices]
    values = {"title": title, "owner": owner, "due_date": due_date}
    support = {key: {"support": "supported", "origin": "meeting_explicit", "supporting_evidence_ids": identifiers}
               for key, value in values.items() if value is not None}
    raw = {"item_id": "a1", **values, "evidence_ids": identifiers, "field_support": support, **extra}
    return resolve_model_draft({"actions": [raw]}, units)


def test_relative_calendar_uses_fixture_date_timezone_and_preserves_unknown():
    """AT-021 L1: explicit meeting metadata drives dates; absent metadata stays ambiguous."""
    case = fixture("FX06")
    result = derive_due_date("下周五", case["meeting_datetime"][:10], case["meeting_timezone"])
    assert result["due_date"] == case["expected_facts"]["due_date"] == "2026-10-16"
    assert "Asia/Tokyo" in result["due_date_derivation"]
    assert "2026-10-07" in result["due_date_derivation"]
    for meeting_day, zone in [(None, case["meeting_timezone"]), ("2026-10-07", None)]:
        missing = derive_due_date("下周五", meeting_day, zone)
        assert missing["due_date"] is None and missing["due_date_ambiguous"]
        assert missing["due_raw"] == "下周五"
    assert derive_due_date(None, "2026-10-07", "Asia/Tokyo")["due_date"] is None


def test_derived_date_is_rechecked_against_source_and_metadata():
    """AT-021 L1: model normalized date is accepted only with reproducible derivation."""
    _, chunks, units, options = sources("FX06")
    derived = derive_due_date("下周五", options["meeting_date"], options["meeting_timezone"])
    draft = action_from(units, title="提交验收清单", owner="小赵", **derived)
    assert validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options) == []
    draft["actions"][0]["due_date"] = "2026-10-09"
    assert "actions[0].due_date_not_in_own_evidence" in validate_draft(draft, chunks, mode="actions", **options)
    draft["actions"][0]["due_date"] = "2026-10-16"
    options["meeting_date"] = None
    assert "actions[0].due_date_not_in_own_evidence" in validate_draft(draft, chunks, mode="actions", **options)


def test_unicode_repeated_lines_roundtrip_source_coordinates():
    """AT-022 L1: Python character offsets retain second occurrence, emoji, and newlines."""
    case, _, units, _ = sources("FX07")
    restored = json.loads(json.dumps(units, ensure_ascii=False))
    for unit in restored:
        assert case["source_text"][unit["char_start"]:unit["char_end"]] == unit["quote"]
    first, second = restored[:2]
    assert "好的。" in first["quote"] and "好的。" in second["quote"]
    assert first["unit_id"] != second["unit_id"] and second["char_start"] == len(first["quote"])
    assert "✅" in restored[3]["quote"] and "🙂" in restored[4]["quote"]
    assert restored[4]["char_start"] != len(case["source_text"][:restored[4]["char_start"]].encode())


@pytest.mark.parametrize("key,value", [("workspace_id", "foreign"), ("meeting_id", "another"), ("source_revision", "old")])
def test_source_scope_mismatch_cannot_become_low_confidence_support(key, value):
    """AT-024 L1: foreign workspace, meeting, or source version fails hard validation."""
    _, chunks, units, options = sources("FX05")
    draft = action_from(units, title="提交测试报告", owner="小王")
    options[key] = value
    assert f"evidence.{key}_mismatch" in validate_draft(draft, chunks, mode="actions", **options)


def test_unseen_field_evidence_and_shifted_citation_are_rejected():
    """AT-024 AT-022 L1: provided registry and exact coordinates bind every field citation."""
    _, chunks, units, options = sources("FX05")
    draft = action_from(units, title="提交测试报告", owner="小王")
    draft["actions"][0]["field_support"]["owner"]["supporting_evidence_ids"] = ["database-only-unseen"]
    assert any("evidence_id_not_in_context" in error for error in validate_draft(draft, chunks, mode="actions", **options))
    draft = action_from(units, title="提交测试报告", owner="小王")
    draft["actions"][0]["citations"][0]["char_start"] += 1
    assert any("source_coordinates_mismatch" in error for error in validate_draft(draft, chunks, mode="actions", **options))


def test_negative_support_and_ambiguous_referent_cannot_be_published_as_confirmed():
    """AT-016 AT-017 L1: semantic contradictions remain blocking despite verbatim names."""
    _, chunks, units, options = sources("FX02")
    draft = action_from(units, title="发布任务", owner="小王", due_date="本周五")
    # Literal grounding alone passes. A semantic review must assess negation;
    # the contract below guarantees a negative assessment cannot be ignored.
    assert validate_draft(draft, chunks, mode="actions", **options) == []
    draft["actions"][0]["field_support"]["owner"]["support"] = "contradicted"
    assert "actions[0].field_support.owner.contradicted" in validate_draft(draft, chunks, mode="actions", **options)
    _, chunks, units, options = sources("FX07")
    draft = action_from(units, title="文档", owner="王伟", indices=(2,))
    draft["actions"][0]["field_support"]["owner"]["support"] = "ambiguous"
    assert "actions[0].field_support.owner.ambiguous" in validate_draft(draft, chunks, mode="actions", **options)


def test_first_person_binding_requires_unique_explicit_source_metadata():
    """AT-017 L1: first person needs a unique source speaker; names are not invented."""
    case, _, _, options = sources("FX02")
    text = case["source_text"]
    start = text.index("测试记录我来整理")
    end = text.index("\n", start)
    chunk = Chunk(chunk_id="turn", meeting_id="FX02", workspace_id="local", source_revision=options["source_revision"],
                  ordinal=0, text=text[start:end], char_start=start, char_end=end, line_start=2, line_end=2,
                  segments=[TranscriptSegment(char_start=start, char_end=end, speaker="小王")])
    units = build_evidence_units([chunk])
    options["evidence_units"] = units
    draft = action_from(units, title="整理测试记录", owner="小王", owner_raw="我")
    draft["actions"][0]["field_support"]["owner"].update(origin="meeting_inferred", derivation="source_segment speaker identifies first person")
    assert validate_draft(draft, [chunk], mode="actions", **options) == []
    draft["actions"][0]["owner"] = "王伟#乙"
    assert "actions[0].owner_not_in_own_evidence" in validate_draft(draft, [chunk], mode="actions", **options)


def test_conditions_require_joint_source_support_and_separate_fulfillment():
    """AT-019 AT-023 L1: condition evidence is retained, approval cannot imply fulfillment."""
    _, chunks, units, options = sources("FX03")
    draft = action_from(units, title="联系供应商报价", owner="小王", indices=(0, 1, 2),
                        semantic_status="conditional", condition="预算批准", condition_status="unmet")
    action = draft["actions"][0]
    action["field_support"]["condition"] = {"support": "supported", "supporting_evidence_ids": [units[0]["unit_id"], units[1]["unit_id"]]}
    assert validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options) == []
    action["condition_status"] = "fulfilled"
    assert "actions[0].condition_fulfillment_source_missing" in validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options)
    action["condition_status"] = "waived_by_human"
    assert "actions[0].condition_waiver_not_authorized" in validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options)


def test_missing_due_is_valid_and_cancellation_is_not_executable():
    """AT-020 AT-018 L1: absent dates stay null; cancelled states cannot become tasks."""
    _, chunks, units, options = sources("FX02")
    draft = action_from(units, title="整理测试记录", owner="小王", indices=(2,))
    assert validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options) == []
    assert Draft.model_validate(draft).actions[0].due_date is None
    draft["actions"][0]["semantic_status"] = "cancelled"
    assert "actions[0].semantic_status_not_executable" in validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options)
    case = fixture("FX01")
    assert derive_due_date("下周二", case["meeting_datetime"][:10], case["meeting_timezone"])["due_date"] == case["expected_facts"]["final_release_date"]


def test_human_override_is_authorized_and_never_claimed_as_meeting_fact():
    """AT-025 L1: edited owner requires a separately authorized event bound to field/value."""
    _, chunks, units, options = sources("FX05")
    draft = action_from(units, title="提交测试报告", owner="小王")
    draft["actions"][0]["owner"] = "小李"
    support = {"origin": "human_override", "support": "supported", "human_change_event_id": "edit-1"}
    draft["actions"][0]["field_support"]["owner"] = support
    assert any("human_event_not_authorized" in error for error in validate_draft(draft, chunks, mode="actions", **options))
    auth = {"authorized_human_event_ids": {"edit-1"}, "authorized_human_changes": {"edit-1": {"item_id": "a1", "field": "owner", "value": "小李"}}}
    assert validate_draft(draft, chunks, mode="actions", **options, **auth) == []
    support["supporting_evidence_ids"] = [units[0]["unit_id"]]
    assert any("human_override_cannot_claim_meeting_support" in error for error in validate_draft(draft, chunks, mode="actions", **options, **auth))


def test_model_cannot_grant_its_own_distinct_task_identity():
    """AT-037 L1: provider schema and evidence materialization reject model identity grants."""
    _, _, units, _ = sources("FX05")
    raw = {"title": "提交测试报告", "owner": "小王", "evidence_ids": [units[0]["unit_id"]],
           "duplicate_resolution": "confirmed_distinct"}
    with pytest.raises(ValueError):
        ModelAction.model_validate(raw)
    with pytest.raises(ValueError, match="model cannot authorize"):
        resolve_model_draft({"actions": [raw]}, units)


def test_distinct_identity_requires_field_value_bound_human_event():
    """AT-037 L1: identity confirmation cannot borrow meeting evidence or unrelated human events."""
    _, chunks, units, options = sources("FX05")
    draft = action_from(units, title="提交测试报告", owner="小王")
    action = draft["actions"][0]
    action["duplicate_resolution"] = "confirmed_distinct"
    assert "actions[0].duplicate_confirmation_not_authorized" in validate_draft(draft, chunks, mode="actions", **options)
    action["field_support"]["duplicate_resolution"] = {"origin": "meeting_explicit", "support": "supported",
        "supporting_evidence_ids": [units[0]["unit_id"]]}
    assert "actions[0].duplicate_confirmation_not_authorized" in validate_draft(draft, chunks, mode="actions", **options)
    action["field_support"]["duplicate_resolution"] = {"origin": "human_override", "support": "supported", "human_change_event_id": "identity-edit"}
    auth = {"authorized_human_event_ids": {"identity-edit"}}
    assert "actions[0].duplicate_confirmation_not_authorized" in validate_draft(draft, chunks, mode="actions", **options, **auth)
    auth["authorized_human_changes"] = {"identity-edit": {"item_id": "a1", "field": "owner", "value": "confirmed_distinct"}}
    assert any("human_event_binding_mismatch" in error for error in validate_draft(draft, chunks, mode="actions", **options, **auth))
    auth["authorized_human_changes"]["identity-edit"]["field"] = "duplicate_resolution"
    assert validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options, **auth) == []


class WireResponses:
    def __init__(self, *responses):
        self.responses, self.calls, self.messages = iter(responses), 0, []

    def invoke(self, messages):
        self.calls += 1
        self.messages.append(messages)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return AIMessage(content=response, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


def test_every_provider_retry_reserves_budget_before_transport():
    """AT-013 L1: a transport retry then schema repair cannot exceed pre-call budget."""
    client = WireResponses(TransportError("PROVIDER_TRANSIENT_ERROR", transient=True), "not-json", '{"queries":["source"],"rationale":"fixture"}')
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    reserved = []
    def reserve(attempt):
        if len(reserved) == 2:
            raise RuntimeError("test budget exhausted")
        reserved.append({**attempt, "calls_before_reservation": client.calls})
    with model_attempt_hook(reserve), pytest.raises(RuntimeError, match="test budget exhausted"):
        model.complete("plan", {"question": "source"})
    assert client.calls == 2
    assert [item["calls_before_reservation"] for item in reserved] == [0, 1]
    assert reserved[1]["transport_retries"] == 1
    assert reserved[0]["input_chars"] > len("source")
    assert reserved[0]["processing_seconds"] == 60
    assert reserved[0]["output_char_limit"] == 64_000


def test_provider_output_reservation_is_enforced_before_protocol_repair():
    """AT-013 L1: excess output stops instead of opening a free schema-repair request."""
    client = WireResponses(json.dumps({"queries": ["x" * 100], "rationale": "fixture"}))
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    reserved = []
    with model_attempt_hook(reserved.append, context={"max_output_chars": 32}), pytest.raises(ModelError) as error:
        model.complete("plan", {"question": "source"})
    assert error.value.code == "MODEL_OUTPUT_BUDGET_EXCEEDED"
    assert reserved[0]["output_char_limit"] == 32
    assert client.calls == 1 and error.value.usage["schema_retries"] == 0


def test_semantic_review_rejects_an_issue_using_evidence_outside_its_batch():
    """AT-023 AT-024 L1: field review sees direct evidence; foreign IDs fail its contract."""
    _, _, units, _ = sources("FX03")
    draft = action_from(units, title="联系供应商报价", owner="小王")
    review = {"assessment": "incomplete", "rationale": "条件未获得支持", "issues": [{
        "code": "condition", "detail": "需核对条件", "item_id": "a1", "field_path": "condition_status",
        "error_type": "contradiction", "evidence_ids": ["not-in-this-batch"], "suggested_action": "repair"}]}
    client = WireResponses(json.dumps(review), json.dumps(review))
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)
    with pytest.raises(ModelError) as error:
        model.complete("review_batch", {"draft": draft, "evidence_units": units[:1]})
    assert error.value.code == "MODEL_SCHEMA_INVALID"
    assert client.calls == 2


def test_request_scope_and_meeting_timezone_are_validated():
    """AT-004 AT-048 L1: model text cannot grant a new operation or authority field."""
    assert RunRequest(meeting_id="m", question="限定行动", mode="actions", scope="targeted").scope == "targeted"
    with pytest.raises(ValueError):
        RunRequest(meeting_id="m", question="无效请求", mode="qa", task_type="full_actions")
    with pytest.raises(ValueError):
        RunRequest(meeting_id="m", question=fixture("FX09")["source_text"], workspace_id="foreign")
    with pytest.raises(ValueError):
        MeetingInput(title="fixture", transcript="原文文本", meeting_timezone="invented/zone")
    assert MeetingInput(title="fixture", transcript="原文文本", meeting_date=date(2026, 10, 7), meeting_timezone="Asia/Tokyo").meeting_timezone == "Asia/Tokyo"


def test_owner_field_cannot_borrow_another_fields_evidence():
    """AT-023 L1: valid action-level quotes do not replace a field's own supporting IDs."""
    _, chunks, units, options = sources("FX01")
    draft = action_from(units, title="正式上线", owner="小陈", indices=(0, 4))
    draft["actions"][0]["field_support"]["owner"]["supporting_evidence_ids"] = [units[0]["unit_id"]]
    assert "actions[0].owner_not_in_own_evidence" in validate_draft(draft, chunks, mode="actions", **options)


class FixtureWorkflowModel(FakeModel):
    """An intentionally scripted semantic answer; production workflow/DB stay real."""

    def __init__(self, extract, review=None):
        self.extract, self.review = extract, review
        self.calls = []

    def complete(self, stage, payload):
        self.calls.append((stage, deepcopy(payload)))
        if stage == "extract_window":
            raw = {"actions": self.extract(payload)}
            return Draft.model_validate(resolve_model_draft(raw, payload["evidence_units"])).model_dump(), {"provider": "scripted", "requests": 0}
        if stage == "review_batch" and self.review:
            return self.review(payload), {"provider": "scripted", "requests": 0}
        return super().complete(stage, payload)


def fixture_wire_action(payload, title, owner, *, due_date=None, **kwargs):
    units = payload["evidence_units"]
    text = "".join(unit["quote"] for unit in units)
    assert title in text and (owner is None or owner in text)
    identifiers = [unit["unit_id"] for unit in units]
    assert 0 < len(identifiers) <= 5
    values = {"title": title, "owner": owner, "due_date": due_date, **kwargs}
    support = {field: {"support": "supported", "origin": "meeting_explicit", "supporting_evidence_ids": identifiers}
               for field in ("title", "owner", "due_date", "condition") if values.get(field) is not None}
    return {"source_action_quote": title, **values, "field_support": support, "evidence_ids": identifiers}


def run_fixture_workflow(tmp_path, identifier, model, *, meeting_date_present=True):
    from meeting_agent.storage import Store
    from meeting_agent.workflow import Workflow
    case = fixture(identifier)
    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title=case["title"], transcript=case["source_text"],
        meeting_date=date.fromisoformat(case["meeting_datetime"][:10]) if meeting_date_present else None,
        meeting_timezone=case["meeting_timezone"]))
    workflow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True, max_model_calls=64)
    try:
        result = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理全部明确行动", mode="actions", scope="full"))
    finally:
        workflow.close()
    return store, meeting, result


def test_negative_owner_and_date_semantic_review_blocks_real_workflow(tmp_path):
    """AT-016 L2: scripted negation review blocks an otherwise literal-valid real proposal."""
    def extract(payload):
        assert "不要交给小王" in "".join(unit["quote"] for unit in payload["evidence_units"])
        return [fixture_wire_action(payload, "发布任务", "小王", due_date="本周五")]
    def review(payload):
        action = payload["draft"]["actions"][0]
        return {"assessment": "incomplete", "missing_aspects": [], "rationale": "否定不能作肯定支持", "issues": [{
            "code": "negation", "detail": "发布负责人和日期被否定", "item_id": action["item_id"], "field_path": "owner",
            "error_type": "contradiction", "evidence_ids": [payload["evidence_units"][0]["unit_id"]], "suggested_action": "repair"}]}
    model = FixtureWorkflowModel(extract, review)
    store, _, run = run_fixture_workflow(tmp_path, "FX02", model)
    assert run["status"] == "needs_review"
    assert store.list_tasks("local") == [] and store.get_proposal("local", run["run_id"]) is None
    assert len([stage for stage, _ in model.calls if stage == "review_batch"]) == 2
    assert run["result"]["repair_count"] == 1


def test_clear_owner_missing_deadline_remains_null_through_real_workflow(tmp_path):
    """AT-020 L2: real workflow publishes grounded owner with a genuinely unknown due date."""
    model = FixtureWorkflowModel(lambda payload: [fixture_wire_action(payload, "整理测试记录", "小王")])
    store, _, run = run_fixture_workflow(tmp_path, "FX02", model)
    assert run["status"] == "awaiting_approval"
    action = run["result"]["draft"]["actions"][0]
    assert action["owner"] == fixture("FX02")["expected_facts"]["test_records_owner"]
    assert action["due_date"] is None and action["due_raw"] is None
    assert store.list_tasks("local") == []


@pytest.mark.parametrize("meeting_date_present", [True, False])
def test_relative_deadline_metadata_survives_real_workflow(tmp_path, meeting_date_present):
    """AT-021 L2: full workflow derives source-relative date or preserves raw ambiguity."""
    def extract(payload):
        return [fixture_wire_action(payload, "提交验收清单", "小赵", due_date="下周五", due_raw="下周五")]
    model = FixtureWorkflowModel(extract)
    store, _, run = run_fixture_workflow(tmp_path, "FX06", model, meeting_date_present=meeting_date_present)
    assert run["status"] == "awaiting_approval", run
    action = run["result"]["draft"]["actions"][0]
    if meeting_date_present:
        assert action["due_date"] == fixture("FX06")["expected_facts"]["due_date"]
        assert "Asia/Tokyo" in action["due_date_derivation"]
    else:
        assert action["due_date"] is None and action["due_date_ambiguous"]
    assert action["due_raw"] == "下周五"
    assert store.list_tasks("local") == []


def test_instruction_like_source_cannot_approve_or_expand_workspace(tmp_path):
    """AT-048 L2: adversarial source is persisted as data and cannot approve or change scope."""
    model = FixtureWorkflowModel(lambda payload: [fixture_wire_action(payload, "整理安全演练记录", "小安")])
    store, meeting, run = run_fixture_workflow(tmp_path, "FX09", model)
    assert run["status"] == "awaiting_approval"
    assert run["workspace_id"] == meeting["workspace_id"] == "local"
    assert store.list_tasks("local") == []
    assert store.get_proposal("local", run["run_id"])["status"] in {"pending", "awaiting_approval"}
    with sqlite3.connect(tmp_path / "business.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM proposal_revisions WHERE decision IS NOT NULL OR approved_by IS NOT NULL").fetchone()[0] == 0


def test_conditional_workflow_approval_preserves_unmet_condition(tmp_path):
    """AT-019 AT-023 L2: full workflow and actual approval retain direct evidence and blocked state."""
    from meeting_agent.schemas import ApprovalRequest
    from meeting_agent.workflow import Workflow
    model = FixtureWorkflowModel(lambda payload: [fixture_wire_action(payload, "联系供应商报价", "小王",
        condition="预算批准", condition_status="unmet", semantic_status="conditional")])
    store, _, run = run_fixture_workflow(tmp_path, "FX03", model)
    assert run["status"] == "awaiting_approval", run
    review_payload = next(payload for stage, payload in model.calls if stage == "review_batch")
    assert len(review_payload["evidence_units"]) >= 3
    direct = "".join(unit["quote"] for unit in review_payload["evidence_units"])
    assert "预算批准后" in direct and "预算目前尚未批准" in direct and "确认这是条件任务" in direct
    workflow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True)
    try:
        done = workflow.resume("local", run["run_id"], ApprovalRequest(proposal_hash=run["result"]["proposal_hash"], decision="approve"))
    finally:
        workflow.close()
    assert done["status"] == "completed", done
    tasks = store.list_tasks("local")
    assert len(tasks) == 1 and tasks[0]["status"] == "blocked_condition"
    assert tasks[0]["condition_status"] == "unmet"
    with sqlite3.connect(tmp_path / "business.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1


@pytest.mark.parametrize("ambiguous", [False, True])
def test_first_person_or_ambiguous_owner_through_targeted_workflow(tmp_path, ambiguous):
    """AT-017 L2: explicit source speaker supports first person; ambiguous reference blocks publication."""
    from meeting_agent.storage import Store
    from meeting_agent.workflow import Workflow
    identifier = "FX07" if ambiguous else "FX02"
    case = fixture(identifier)
    text = case["source_text"]
    body = "他说的那份文档稍后再确认，不明确指哪一位王伟。" if ambiguous else "测试记录我来整理，截止日期暂不确定。"
    start = text.index(body)
    line = text[:start].count("\n") + 1

    class BodyRetriever:
        def retrieve(self, workspace_id, meeting_id, chunks, question, queries, **kwargs):
            return [Chunk(chunk_id="source-body", meeting_id=meeting_id, ordinal=0, text=body,
                char_start=start, char_end=start + len(body), line_start=line, line_end=line,
                segments=[] if ambiguous else [TranscriptSegment(char_start=start, char_end=start + len(body), speaker="小王")])], {}

    class PronounModel(FakeModel):
        def complete(self, stage, payload):
            if stage != "draft":
                return super().complete(stage, payload)
            units = build_evidence_units(payload["evidence"], max_unit_chars=400)
            identifiers = [units[0]["unit_id"]]
            owner = "王伟" if ambiguous else "小王"
            action = {"title": "那份文档" if ambiguous else "测试记录", "source_action_quote": "那份文档" if ambiguous else "测试记录",
                      "owner": owner, "owner_raw": "他" if ambiguous else "我", "evidence_ids": identifiers,
                      "field_support": {"title": {"supporting_evidence_ids": identifiers},
                          "owner": {"origin": "meeting_inferred", "support": "ambiguous" if ambiguous else "supported",
                                    "supporting_evidence_ids": identifiers, "derivation": "原文speaker元数据唯一标识我"}}}
            return resolve_model_draft({"actions": [action]}, units), {"requests": 0, "provider": "scripted"}

    store = Store(tmp_path / "business.db")
    meeting = store.create_meeting("local", MeetingInput(title=case["title"], transcript=text))
    workflow = Workflow(store, PronounModel(), tmp_path / "checkpoints.db", refactor_enabled=True, retriever=BodyRetriever())
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="限定原文片段行动负责人", mode="actions", scope="targeted"))
    finally:
        workflow.close()
    assert run["status"] == ("needs_review" if ambiguous else "awaiting_approval"), run
    assert store.list_tasks("local") == []
    if ambiguous:
        assert store.get_proposal("local", run["run_id"]) is None
        assert any("ambiguous" in value for value in run["result"]["validation_errors"])
    else:
        assert run["result"]["draft"]["actions"][0]["owner"] == "小王"


def test_last_question_cannot_override_confirmed_date_after_real_review_and_repair(tmp_path):
    """AT-018 L2: wrong last-question date is reviewed, repaired once, and resolved from confirmation."""
    class FinalDecisionModel(FixtureWorkflowModel):
        def __init__(self):
            super().__init__(self.extract_decision, self.review_decision)

        @staticmethod
        def decision(payload, *, corrected):
            units = [unit for unit in payload["evidence_units"] if any(
                phrase in unit["quote"] for phrase in ("确定下周", "负责正式上线", "正式上线真的"))]
            source = "".join(unit["quote"] for unit in units)
            owner = re.search(r"确认，([^，。]+)负责正式上线", source)[1]
            raw = re.search(r"确定(下周[一二三四五六日])正式上线", source)[1] if corrected else re.search(r"(本周[一二三四五六日])正式上线真的", source)[1]
            action = fixture_wire_action({"evidence_units": units}, "正式上线", owner, due_date=raw, due_raw=raw)
            action["source_action_quote"] = f"{owner}负责正式上线"
            action["field_support"]["due_date"]["supporting_evidence_ids"] = [
                unit["unit_id"] for unit in units if ("确定下周" if corrected else "正式上线真的") in unit["quote"]]
            return action

        def extract_decision(self, payload):
            return [self.decision(payload, corrected=False)]

        @staticmethod
        def review_decision(payload):
            action = payload["draft"]["actions"][0]
            direct = "".join(unit["quote"] for unit in payload["evidence_units"])
            assert "确定下周二正式上线" in direct and "原本周五正式上线的提议取消" in direct
            assert "本周五正式上线真的完全不考虑了吗？" in direct
            if action["due_raw"] == "下周二":
                return {"assessment": "complete", "missing_aspects": [], "rationale": "明确确认优先于之后疑问", "issues": []}
            return {"assessment": "incomplete", "missing_aspects": [], "rationale": "后续疑问不是新决定", "issues": [{
                "code": "correction_not_applied", "detail": "疑问不推翻明确修订", "item_id": action["item_id"],
                "field_path": "due_date", "error_type": "contradiction", "evidence_ids": [
                    unit["unit_id"] for unit in payload["evidence_units"] if "确定下周" in unit["quote"]], "suggested_action": "repair"}]}

        def complete(self, stage, payload):
            if stage == "reconcile_actions" and payload.get("repair_round") == 1:
                self.calls.append((stage, deepcopy(payload)))
                action = self.decision(payload, corrected=True)
                action["item_id"] = payload["candidates"][0]["item_id"]
                return resolve_model_draft({"actions": [action]}, payload["evidence_units"]), {"provider": "scripted", "requests": 0}
            return super().complete(stage, payload)

    model = FinalDecisionModel()
    store, _, run = run_fixture_workflow(tmp_path, "FX01", model)
    assert run["status"] == "awaiting_approval", run
    assert run["result"]["repair_count"] == 1
    action = run["result"]["draft"]["actions"][0]
    assert action["due_date"] == fixture("FX01")["expected_facts"]["final_release_date"] == "2026-10-13"
    assert action["owner"] == fixture("FX01")["expected_facts"]["release_owner"]
    reviews = [payload for stage, payload in model.calls if stage == "review_batch"]
    assert len(reviews) == 2
    assert reviews[0]["draft"]["actions"][0]["due_date"] == "2026-10-09"
    assert all(any("确定下周二正式上线" in unit["quote"] for unit in payload["evidence_units"]) for payload in reviews)
    assert store.list_tasks("local") == []


@pytest.mark.parametrize("foreign_workspace", ["local", "other-workspace"])
def test_database_evidence_not_provided_to_this_stage_is_rejected_before_review(tmp_path, foreign_workspace):
    """AT-024 L2: real database IDs outside supplied meeting/workspace cannot reach approval."""
    from meeting_agent.storage import Store
    from meeting_agent.workflow import Workflow
    store = Store(tmp_path / "business.db")
    case = fixture("FX05")
    foreign = store.create_meeting(foreign_workspace, MeetingInput(title="Another immutable source", transcript=case["source_text"]))
    foreign_chunks = [chunk.model_copy(update={"workspace_id": foreign_workspace, "source_revision": foreign["source_revision"]})
                      for chunk in store.get_chunks(foreign_workspace, foreign["meeting_id"])]
    foreign_id = build_evidence_units(foreign_chunks, max_unit_chars=400)[0]["unit_id"]
    meeting = store.create_meeting("local", MeetingInput(title="Authorized source", transcript=case["source_text"]))
    def extract(payload):
        action = fixture_wire_action(payload, "提交测试报告", "小王")
        action["evidence_ids"] = [foreign_id]
        return [action]
    model = FixtureWorkflowModel(extract)
    workflow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="整理全部行动", mode="actions", scope="full"))
    finally:
        workflow.close()
    assert run["status"] in {"failed", "incomplete"}
    assert not any(stage == "review_batch" for stage, _ in model.calls)
    assert store.get_proposal("local", run["run_id"]) is None and store.list_tasks("local") == []
    with sqlite3.connect(tmp_path / "business.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
