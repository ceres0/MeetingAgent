"""Saved real-output regressions and explicitly scripted semantic corrections.

No provider request is made. Historical outputs are immutable excerpts; parser
and identity improvements are distinct from a new model understanding the source.
"""

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from meeting_agent.action_reconciliation import (
    normalize_scan_candidates,
    validate_coalesced_actions,
)
from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.full_scan import candidate_groups, window_evidence
from meeting_agent.provider import DeepSeekModel, validate_action_reconciliation
from meeting_agent.schemas import MeetingInput, ModelAction, RunRequest
from meeting_agent.semantic_dates import derive_due_date, normalize_action_due_date
from meeting_agent.storage import Conflict, Forbidden, Store
from meeting_agent.validation import validate_draft

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/journey_failures_v1.json").read_text())
EXCERPTS = {item["id"]: item for item in FIXTURE["saved_excerpts"]}
SOURCES = {item["id"]: item for item in FIXTURE["sources"]}
EDGES = {item["id"]: item for item in FIXTURE["new_edge_cases"]}


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def value(identifier):
    return deepcopy(EXCERPTS[identifier]["value"])


def unit_chunks(units):
    """These saved full-scan units cover entire original line-sized chunks."""
    return [{"chunk_id": unit["chunk_id"], "text": unit["quote"],
             **{key: unit[key] for key in ("char_start", "char_end", "line_start", "line_end",
                                           "meeting_id", "workspace_id", "source_revision")}}
            for unit in units]


def wire_action(action):
    """Remove materialized citations for the provider's evidence-ID contract."""
    result = {key: deepcopy(value) for key, value in action.items() if key in ModelAction.model_fields}
    result["evidence_ids"] = [citation["evidence_id"] for citation in action["citations"]]
    return result


def test_saved_excerpts_are_unchanged_and_traceable_to_original_records():
    for item in EXCERPTS.values():
        assert canonical_hash(item["value"]) == item["excerpt_sha256"]
    archive = ROOT / FIXTURE["provenance"]["source_log"]
    if archive.exists():
        raw = archive.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == FIXTURE["provenance"]["source_log_sha256"]
        rows = json.loads(raw)
        for item in EXCERPTS.values():
            row = rows[item["record_index"]]
            assert canonical_hash(row) == item["record_sha256"]
            selected = row
            for key in item["json_path"].split("."):
                selected = selected[key]
            if item["selected_indices"] is not None:
                selected = [selected[index] for index in item["selected_indices"]]
            assert selected == item["value"]


@pytest.mark.parametrize("index,expected", list(enumerate(FIXTURE["regression_expectations"]["jv04_direct_dates"])))
def test_saved_jv04_raw_dates_resolve_without_overwriting_raw_or_support(index, expected):
    action = value("jv04_direct_dates")[index]
    original = deepcopy(action)
    normalize_action_due_date(action, "2026-10-09", "Asia/Shanghai")
    assert action["due_date"] == expected
    assert action["due_date_ambiguous"] is False
    assert action["due_raw"] == original["due_raw"]
    assert action["citations"] == original["citations"]
    assert action["field_support"]["due_date"]["support"] == original["field_support"]["due_date"]["support"]
    assert action["field_support"]["due_date"]["supporting_evidence_ids"] == original["field_support"]["due_date"]["supporting_evidence_ids"]
    assert action["due_date_derivation"]


@pytest.mark.parametrize("edge_id", [item["id"] for item in FIXTURE["new_edge_cases"] if item["kind"] == "date"])
def test_calendar_fix_preserves_negation_conflict_and_year_boundaries(edge_id):
    edge = EDGES[edge_id]
    derived = derive_due_date(edge["raw"], edge["meeting_date"], edge["meeting_timezone"])
    assert derived["due_date"] == edge["expected_due_date"]
    assert derived["due_date_ambiguous"] is edge["expected_ambiguous"]
    assert derived["due_raw"] == edge["raw"]


def test_date_parser_cannot_make_a_forged_date_source_supported():
    action = value("jv04_direct_dates")[1]
    evidence, units = value("jv04_direct_payload_evidence"), value("jv04_direct_payload_units")
    first = evidence[0]
    options = dict(mode="actions", evidence_units=units, strict_semantics=True,
                   workspace_id=first["workspace_id"], meeting_id=first["meeting_id"],
                   source_revision=first["source_revision"], transcript=SOURCES["reading_20261009"]["transcript"],
                   meeting_date="2026-10-09", meeting_timezone="Asia/Shanghai")
    normalize_action_due_date(action, "2026-10-09", "Asia/Shanghai")
    assert validate_draft({"actions": [action]}, evidence, **options) == []
    action["due_raw"] = "2026-10-19"  # A test corruption, never a modification to saved output.
    normalize_action_due_date(action, "2026-10-09", "Asia/Shanghai")
    errors = validate_draft({"actions": [action]}, evidence, **options)
    assert "actions[0].due_raw_not_in_own_evidence" in errors
    assert "actions[0].due_date_not_in_own_evidence" in errors


def test_saved_overlap_candidates_share_review_group_without_silent_fact_loss():
    candidates = value("jv04_overlap_candidates")
    evidence = unit_chunks(value("jv04_overlap_payload_units"))
    revision = evidence[0]["source_revision"]
    normalized = normalize_scan_candidates(candidates, evidence, revision)
    # The source is the same, but old due/condition/provenance facts disagree.
    # Group for one source review instead of erasing one variant in code.
    assert len(normalized["candidates"]) == 2
    assert {item["item_id"] for item in normalized["candidates"]} == {item["item_id"] for item in candidates}
    groups = candidate_groups(normalized["candidates"], evidence, revision)
    assert len(groups) == 1 and len(groups[0]) == 2
    assert candidates == EXCERPTS["jv04_overlap_candidates"]["value"]


def test_saved_related_ids_alone_do_not_authorize_dropping_a_candidate():
    candidates = value("jv04_overlap_candidates")
    actions = value("jv04_linked_duplicate_output")
    evidence = unit_chunks(value("jv04_overlap_payload_units"))
    result = validate_coalesced_actions(actions[:1], candidates, evidence, evidence[0]["source_revision"])
    assert "unexplained_candidate_loss" in result["errors"]
    assert result["unexplained_candidate_ids"] == [candidates[1]["item_id"]]
    # Old responses with relation IDs must not silently satisfy the new ledger.
    with pytest.raises(ValidationError):
        validate_action_reconciliation({"actions": [wire_action(action) for action in actions],
                                        "uncertainties": []},
                                       {"candidates": candidates, "evidence_units": value("jv04_overlap_payload_units")})


def test_new_provider_contract_carries_saved_candidate_and_source_for_scripted_repair():
    """Inspect the real provider adapter with one controlled, non-network response."""
    saved = value("jv05_false_condition")[0]
    payload = value("jv05_extraction_payload")
    payload.pop("window", None)
    payload.pop("previous_candidates", None)
    payload["candidates"] = [deepcopy(saved)]
    scripted = wire_action(saved)
    scripted.update(condition=None, semantic_status="confirmed", condition_status="unknown")
    scripted["field_support"].pop("condition", None)
    scripted["field_support"]["condition_status"] = {
        "origin": "meeting_inferred", "support": "insufficient", "derivation": None}
    response = {"actions": [scripted], "uncertainties": ["负责人尚未确定，留待人工补充。"],
                "dispositions": [{"candidate_id": saved["item_id"], "disposition": "retained",
                                  "target_item_id": saved["item_id"],
                                  "evidence_ids": [scripted["evidence_ids"][0]],
                                  "reason": "原文明确要求核对，缺负责人不改变这项承诺。"}]}
    observed = []
    model = DeepSeekModel(Settings(_env_file=None, provider="deepseek"), client=object())

    def invoke(_client, messages, schema):
        observed.append({"payload": json.loads(messages[1].content), "schema": deepcopy(schema)})
        return SimpleNamespace(content=json.dumps(response, ensure_ascii=False),
                               usage_metadata={}, response_metadata={})

    model._invoke = invoke
    output, usage = model.complete("reconcile_actions", payload)
    assert len(observed) == 1 and usage["schema_retries"] == 0
    assert observed[0]["schema"]["title"] == "ModelActionReconciliation"
    assert "dispositions" in observed[0]["schema"]["required"]
    assert observed[0]["payload"]["candidates"] == [saved]
    assert [(unit["unit_id"], unit["quote"]) for unit in observed[0]["payload"]["evidence_units"]] == [
        (unit["unit_id"], unit["quote"]) for unit in payload["evidence_units"]]
    assert output["actions"][0]["owner"] is None and output["actions"][0]["condition"] is None
    assert output["actions"][0]["semantic_status"] == "confirmed"
    assert output["dispositions"] == response["dispositions"]
    assert saved["condition"] and saved["semantic_status"] == "conditional"


def independent_candidates(edge):
    transcript, revision = edge["transcript"], "fresh-source-revision"
    evidence, candidates = [], []
    for index, item in enumerate(edge["actions"]):
        start = transcript.index(item["quote"])
        chunk = {"chunk_id": f"edge-{index}", "text": item["quote"], "char_start": start,
                 "char_end": start + len(item["quote"]), "workspace_id": "edge",
                 "meeting_id": "edge-meeting", "source_revision": revision}
        evidence.append(chunk)
        candidates.append({"item_id": f"candidate-{index}", "title": item["title"],
                           "owner": item["owner"], "source_action_quote": item["source_action_quote"],
                           "semantic_status": "confirmed", "condition_status": "unknown",
                           "citations": [{key: chunk[key] for key in ("chunk_id", "char_start", "char_end",
                                                                        "workspace_id", "meeting_id", "source_revision")}
                                         | {"quote": item["quote"]}]})
    return candidates, evidence, revision


@pytest.mark.parametrize("edge_id", ["same_label_two_owners", "one_sentence_two_objects"])
def test_source_identity_does_not_merge_independent_work(edge_id):
    edge = EDGES[edge_id]
    candidates, evidence, revision = independent_candidates(edge)
    result = normalize_scan_candidates(candidates, evidence, revision)
    assert len(result["candidates"]) == edge["expected_candidate_count"]
    assert len({item["item_id"] for item in result["candidates"]}) == 2
    assert {(item["title"], item["owner"]) for item in result["candidates"]} == {
        (item["title"], item["owner"]) for item in candidates}


def prepare_saved_action(store, source_id, raw):
    source = SOURCES[source_id]
    meeting = store.create_meeting("replay", MeetingInput.model_validate(
        {key: source[key] for key in MeetingInput.model_fields if key in source}))
    run, _ = store.create_run("replay", RunRequest(meeting_id=meeting["meeting_id"],
        question="离线协议回归", mode="actions", scope="full"))
    store.initialize_refactor_run("replay", run["run_id"], {"task_type": "full_actions"}, {"model_calls": 1})
    chunks = window_evidence(meeting, {"context_start": 0, "context_end": len(meeting["transcript"])})
    units = build_evidence_units(chunks, max_unit_chars=400)
    store.register_run_evidence("replay", run["run_id"], chunks, units)
    by_quote = {unit["quote"]: unit for unit in units}
    action, remap = deepcopy(raw), {}
    for citation in action["citations"]:
        unit = by_quote[citation["quote"]]
        remap[citation["evidence_id"]] = unit["unit_id"]
        citation.update({key: unit[key] for key in ("chunk_id", "quote", "char_start", "char_end", "line_start",
                                                    "line_end", "workspace_id", "meeting_id", "source_revision")})
        citation["evidence_id"] = unit["unit_id"]
    for support in action.get("field_support", {}).values():
        for field in ("supporting_evidence_ids", "contradicting_evidence_ids"):
            support[field] = [remap[identifier] for identifier in support.get(field, [])]
    normalize_action_due_date(action, meeting["meeting_date"], meeting["meeting_timezone"])
    return run, action


def test_scripted_semantic_correction_remains_unapproved_until_human_fills_owner(tmp_path):
    """A controlled NEW response tests the contract; the old model error is retained."""
    saved = value("jv05_false_condition")[0]
    assert saved["semantic_status"] == "conditional" and saved["condition"]
    store = Store(tmp_path / "business.sqlite")
    try:
        run, corrected = prepare_saved_action(store, "exhibit_20261009", saved)
        # Explicit test input correction, not claimed model inference or code repair.
        corrected.update(condition=None, semantic_status="confirmed", condition_status="unknown")
        corrected["field_support"].pop("condition", None)
        corrected["field_support"]["condition_status"] = {
            "origin": "meeting_inferred", "support": "insufficient", "derivation": None}
        proposal = store.save_versioned_proposal("replay", run["run_id"], [corrected], allow_review=True)
        assert proposal["status"] == "needs_review"
        assert store.list_tasks("replay") == []
        with pytest.raises(Conflict):
            store.decide_proposal("replay", run["run_id"], proposal["proposal_hash"], "approve",
                                  revision=proposal["revision"], actor_id="scripted-user")
        revised = store.edit_proposal("replay", run["run_id"], base_revision=proposal["revision"],
            base_hash=proposal["proposal_hash"], patches={corrected["item_id"]: {"owner": "唐宁"}},
            reason="明确的离线人工排班操作", idempotency_key="assign-owner", actor_id="scripted-user")
        assert revised["status"] == "awaiting_approval" and revised["proposal_hash"] != proposal["proposal_hash"]
        assert store.list_tasks("replay") == []
        store.decide_proposal("replay", run["run_id"], revised["proposal_hash"], "approve",
                              revision=revised["revision"], actor_id="scripted-user")
        task = store.execute_proposal("replay", run["run_id"], revised["proposal_hash"],
                                      revision=revised["revision"], actor_id="scripted-user")[0]
        assert task["owner"] == "唐宁" and task["status"] == "open" and task["condition"] is None
        assert task["field_support"]["owner"]["origin"] == "human_override"
        assert EXCERPTS["jv05_false_condition"]["value"][0]["condition"] == saved["condition"]
    finally:
        store.close()


def test_real_prerequisite_stays_blocked_after_scripted_source_quote_repair(tmp_path):
    saved = value("jv04_direct_dates")[2]
    store = Store(tmp_path / "business.sqlite")
    try:
        run, action = prepare_saved_action(store, "reading_20261009", saved)
        action["item_id"] = "saved-vehicle"
        # The saved condition's field evidence omits the citation containing its
        # exact raw_value. Other true quotations cannot substitute for that link.
        with pytest.raises(Forbidden):
            store.save_versioned_proposal("replay", run["run_id"], [action])
        assert store.list_tasks("replay") == []
        # This controlled response repair selects the already provided literal
        # source, retaining the original prerequisite, raw phrase and unmet state.
        support = action["field_support"]["condition"]
        support["supporting_evidence_ids"] = [citation["evidence_id"] for citation in action["citations"]
                                               if support["raw_value"] in citation["quote"]]
        proposal = store.save_versioned_proposal("replay", run["run_id"], [action])
        store.decide_proposal("replay", run["run_id"], proposal["proposal_hash"], "approve",
                              revision=proposal["revision"], actor_id="scripted-user")
        receipt = store.execute_proposal("replay", run["run_id"], proposal["proposal_hash"],
                                         revision=proposal["revision"], actor_id="scripted-user")
        assert len(receipt) == 1
        assert receipt[0]["status"] == "blocked_condition"
        task = store.get_product_task("replay", receipt[0]["task_id"])
        assert task["status"] == "blocked" and task["condition_unresolved"] is True
        assert task["condition"] == saved["condition"]
    finally:
        store.close()


@pytest.mark.parametrize("edge_id", ["real_budget_condition", "missing_owner_not_gate"])
def test_fresh_scripted_missing_field_and_business_gate_are_distinct(edge_id):
    """Independent controlled examples exercise field semantics, not extraction quality."""
    edge = EDGES[edge_id]
    source = {"meeting_id": "controlled-edge", "workspace_id": "edge", "source_revision": "edge-revision",
              "transcript": edge["transcript"]}
    chunks = window_evidence(source, {"context_start": 0, "context_end": len(source["transcript"])})
    units = build_evidence_units(chunks, max_unit_chars=400)
    unit = units[0]
    budget = edge_id == "real_budget_condition"
    action = {"item_id": edge_id, "title": "联系设备租赁方" if budget else "复核走廊指示牌",
              "owner": edge["expected"]["owner"], "condition": edge["expected"]["condition"],
              "semantic_status": edge["expected"]["semantic_status"],
              "condition_status": edge["expected"]["condition_status"],
              "citations": [{key: unit[key] for key in ("chunk_id", "quote", "char_start", "char_end",
                                                          "line_start", "line_end", "workspace_id",
                                                          "meeting_id", "source_revision")}
                            | {"evidence_id": unit["unit_id"]}], "field_support": {}}
    for field in ("title", "owner", "condition"):
        if action[field] is not None:
            action["field_support"][field] = {"origin": "meeting_explicit", "support": "supported",
                                               "raw_value": action[field],
                                               "supporting_evidence_ids": [unit["unit_id"]]}
    if not budget:
        action["field_support"]["owner"] = {"origin": "meeting_inferred", "support": "insufficient",
                                              "derivation": None}
    errors = validate_draft({"actions": [action]}, chunks, mode="actions", evidence_units=units,
                            workspace_id="edge", meeting_id="controlled-edge", source_revision="edge-revision",
                            transcript=source["transcript"], strict_semantics=True)
    assert errors == ([] if budget else ["actions[0].owner_missing_requires_clarification"])
    assert action["condition"] == edge["expected"]["condition"]
