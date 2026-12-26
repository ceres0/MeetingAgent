"""Offline wire replays of L4 failure shapes, not real-model quality evidence."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import (
    PROTOCOL_ERROR_CODES,
    DeepSeekModel,
    ModelError,
    model_attempt_hook,
)
from meeting_agent.review_anchors import validate_action_review
from meeting_agent.schemas import ModelActionCoverageReview, ModelCoverageReview


class Responses:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.messages = []

    def invoke(self, messages):
        self.messages.append([message.content for message in messages])
        return SimpleNamespace(content=json.dumps(next(self.responses), ensure_ascii=False),
                               usage_metadata={"input_tokens": 10, "output_tokens": 5},
                               response_metadata={"finish_reason": "stop"})


def model(client):
    return DeepSeekModel(Settings(_env_file=None, provider="deepseek", api_key="offline-only"), client=client)


def units():
    lines = ["主持人：下周二正式上线，本周五只做内部验证。", "小陈：我负责正式上线操作。"]
    return build_evidence_units([
        {"meeting_id": "m1", "chunk_id": f"c{i}", "text": line, "char_start": i * 100,
         "char_end": i * 100 + len(line), "line_start": i + 1, "line_end": i + 1}
        for i, line in enumerate(lines)
    ])


def payload():
    return {"question": "整理全部已确认或有条件的行动项。", "mode": "actions",
            "draft": {"actions": [{"item_id": "launch", "title": "正式上线", "owner": "小陈"}]},
            "evidence_units": units()}


def omission():
    # Same protocol shape as saved L4 attempt 0047: no existing item to anchor.
    return {"assessment": "incomplete", "rationale": "缺少原文明示的内部验证安排。",
            "missing_aspects": ["内部验证行动"], "issues": [{
                "code": "missing_required", "detail": "已确认内部验证未列入行动清单。",
                "item_id": None, "field_path": "actions", "claim_index": None, "action_index": None,
                "error_type": "content_error", "evidence_ids": [units()[0]["unit_id"]],
                "suggested_action": "supplement"}]}


def derivation_issue():
    # Saved attempt 0116 used this valid action-local provenance path.
    return {"assessment": "incomplete", "rationale": "日期及其推导说明不一致。", "issues": [{
        "code": "field_provenance", "detail": "推导说明说留空，但日期已由程序推导。",
        "item_id": "launch", "field_path": "field_support.due_date.derivation", "action_index": 0,
        "error_type": "contradiction", "evidence_ids": [units()[0]["unit_id"]],
        "suggested_action": "repair"}]}


@pytest.mark.parametrize("review", [omission(), derivation_issue()])
def test_saved_failure_shapes_are_valid_review_findings_without_retry(review):
    client = Responses(review)
    output, usage = model(client).complete("review_batch", payload())
    assert output["assessment"] == "incomplete"
    assert output["issues"][0]["field_path"] == review["issues"][0]["field_path"]
    validate_action_review(output, payload())  # Also validates serialized null item IDs.
    assert len(client.messages) == 1 and usage["schema_retries"] == 0
    wire_schema = json.loads(client.messages[0][0].split("JSON schema:\n", 1)[1])
    assert wire_schema["title"] == "ModelActionCoverageReview"


@pytest.mark.parametrize("changes,code", [
    ({"evidence_ids": []}, "REVIEW_MISSING_ACTION_UNANCHORED"),
    ({"evidence_ids": ["another-batch-id"]}, "REVIEW_EVIDENCE_OUTSIDE_BATCH"),
    ({"item_id": "unknown"}, "REVIEW_MISSING_ACTION_UNANCHORED"),
    ({"item_id": "launch"}, "REVIEW_MISSING_ACTION_UNANCHORED"),
    ({"action_index": 0}, "REVIEW_MISSING_ACTION_UNANCHORED"),
    ({"claim_index": 0}, "REVIEW_MISSING_ACTION_UNANCHORED"),
    ({"code": "contradiction"}, "REVIEW_MISSING_ACTION_UNANCHORED"),
])
def test_missing_action_cannot_borrow_unknown_item_index_or_evidence(changes, code):
    review = omission()
    review["issues"][0].update(changes)
    with pytest.raises(ValueError, match=code):
        validate_action_review(review, payload())
    client = Responses(review, review)
    with pytest.raises(ModelError) as error:
        model(client).complete("review_batch", payload())
    assert len(client.messages) == 2
    assert error.value.usage["schema_diagnostics"][0]["validation_code"] == code
    assert code in client.messages[1][-1]


@pytest.mark.parametrize("changes,code", [
    ({"item_id": "absent"}, "REVIEW_FIELD_ISSUE_UNANCHORED"),
    ({"item_id": None}, "REVIEW_FIELD_ISSUE_UNANCHORED"),
    ({"claim_index": 0}, "REVIEW_FIELD_ISSUE_UNANCHORED"),
    ({"action_index": 1}, "REVIEW_ITEM_INDEX_MISMATCH"),
    ({"evidence_ids": ["another-batch-id"]}, "REVIEW_EVIDENCE_OUTSIDE_BATCH"),
])
def test_existing_item_issue_retains_strict_batch_binding(changes, code):
    review = derivation_issue()
    review["issues"][0].update(changes)
    with pytest.raises(ValueError, match=code):
        validate_action_review(review, payload())


def test_complete_cannot_hide_a_valid_omission_issue():
    review = omission()
    review["assessment"] = "complete"
    with pytest.raises(ValueError, match="REVIEW_COMPLETE_HAS_UNRESOLVED_ISSUES"):
        validate_action_review(review, payload())


def test_unknown_field_path_gets_sanitized_repair_and_both_attempts_are_reserved():
    invalid, valid = derivation_issue(), derivation_issue()
    invalid["issues"][0]["field_path"] = "actions[0].field_support.due_date.derivation"
    invalid["issues"][0]["detail"] = "private-model-output-never-echoed"
    client, reserved = Responses(invalid, valid), []
    with model_attempt_hook(lambda context: reserved.append((len(client.messages), context))):
        output, usage = model(client).complete("review_batch", payload())
    assert output["issues"][0]["field_path"] == "field_support.due_date.derivation"
    assert usage["schema_retries"] == 1
    assert usage["schema_diagnostics"][0]["validation_code"] == "REVIEW_FIELD_PATH_UNKNOWN"
    assert "private-model-output-never-echoed" not in client.messages[1][-1]
    assert "private-model-output-never-echoed" not in json.dumps(usage)
    assert "REVIEW_FIELD_PATH_UNKNOWN" in client.messages[1][-1]
    assert [count for count, _ in reserved] == [0, 1]
    assert reserved[1][1]["schema_retries"] == 1


def test_legacy_qa_schema_does_not_adopt_action_path_restrictions():
    review = derivation_issue()
    review["issues"][0]["field_path"] = "legacy-arbitrary-path"
    ModelCoverageReview.model_validate(review)
    with pytest.raises(ValidationError):
        ModelActionCoverageReview.model_validate(review)


def extraction_response():
    first, second = [unit["unit_id"] for unit in units()]
    # 0087/0088 failure: a valid batch source was absent from the item's selection.
    return {"actions": [{"item_id": "launch", "title": "正式上线", "owner": None,
                         "source_action_quote": "正式上线", "evidence_ids": [second],
                         "field_support": {"semantic_status": {"supporting_evidence_ids": [first]}}}],
            "uncertainties": ["负责人未知"]}


@pytest.mark.parametrize("stage", ["extract_window", "reconcile_actions"])
def test_field_subset_is_strict_and_repair_retains_unknown_owner_candidate(stage):
    invalid = extraction_response()
    valid = deepcopy(invalid)
    valid["actions"][0]["evidence_ids"] = [unit["unit_id"] for unit in units()]
    payload = {"evidence_units": units()}
    if stage == "reconcile_actions":
        payload["candidates"] = resolve_model_draft(valid, units())["actions"]
        ledger = [{"candidate_id": "launch", "disposition": "retained", "target_item_id": "launch",
                   "evidence_ids": [units()[0]["unit_id"]], "reason": "保留原行动，负责人缺失等待补充。"}]
        invalid["dispositions"] = deepcopy(ledger)
        valid["dispositions"] = deepcopy(ledger)
    client = Responses(invalid, valid)
    output, usage = model(client).complete(stage, payload)
    assert usage["schema_retries"] == 1
    assert usage["schema_diagnostics"][0]["validation_code"] == "FIELD_EVIDENCE_NOT_SELECTED"
    assert "FIELD_EVIDENCE_NOT_SELECTED" in client.messages[1][-1]
    assert len(output["actions"]) == 1 and output["actions"][0]["owner"] is None
    assert [cite["quote"] for cite in output["actions"][0]["citations"]] == [unit["quote"] for unit in units()]
    prompt = client.messages[0][0].split("JSON schema:\n", 1)[0]
    assert "先选择response.kind" not in prompt
    if stage == "reconcile_actions":
        assert output["dispositions"] == ledger
        assert output["actions"][0]["item_id"] == "launch"
    else:
        assert "不能删掉真实行动" in prompt


@pytest.mark.parametrize("unknown_location", ["action", "field"])
def test_unknown_evidence_never_repaired_by_widening_authority(unknown_location):
    invalid = extraction_response()
    if unknown_location == "action":
        invalid["actions"][0]["evidence_ids"] = ["foreign-id"]
    else:
        invalid["actions"][0]["field_support"]["semantic_status"]["supporting_evidence_ids"] = ["foreign-id"]
    client = Responses(invalid, invalid)
    with pytest.raises(ModelError) as error:
        model(client).complete("extract_window", {"evidence_units": units()})
    assert len(client.messages) == 2 and error.value.usage["schema_retries"] == 1
    assert all(entry["validation_code"] in PROTOCOL_ERROR_CODES for entry in error.value.usage["schema_diagnostics"])
    assert "foreign-id" not in client.messages[1][-1]


def test_confirmed_action_with_unknown_owner_can_pass_semantic_review():
    review = {"assessment": "complete", "rationale": "行动已确认，负责人未知保留待人工补全。"}
    value = payload()
    value["draft"]["actions"][0]["owner"] = None
    client = Responses(review)
    output, usage = model(client).complete("review_batch", value)
    assert output["assessment"] == "complete" and usage["schema_retries"] == 0
    assert "不因null本身判语义错误" in client.messages[0][0]
