"""R3 workflow/provider contracts with offline, explicitly scripted model replies.

These fixtures verify review routing, repair ownership, and safe diagnostics.
They do not measure a model's ability to judge factual or semantic correctness.
"""

import json
from collections import defaultdict
from contextlib import contextmanager

import pytest
from langchain_core.messages import AIMessage

from meeting_agent.config import Settings
from meeting_agent.provider import DeepSeekModel
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

SOURCE_ONLY = "The display should resemble a television."
SOURCE = (
    "[00:00:01] Lee: Dana will prepare one inventory sheet by Thursday.\r\n"
    f"[00:00:04] Dana: {SOURCE_ONLY}\r\n"
)
QUESTION = "What is Dana's assignment?"
ANSWER = "Dana will prepare one inventory sheet by Thursday."
PRIVATE_REVIEW = "PRIVATE_REJECTED_REVIEW_RESPONSE"
PRIVATE_DRAFT = "PRIVATE_MALFORMED_DRAFT_RESPONSE"


def review_output(*issues, assessment="complete", missing_aspects=None):
    return {
        "assessment": assessment,
        "missing_aspects": missing_aspects or [],
        "rationale": "Explicit fixture assessment.",
        "issues": list(issues),
    }


def answer_output(payload, _attempt=None, *, uncertainties=None):
    return {
        "response": {"kind": "answer"},
        "answer": [{"text": ANSWER, "evidence_ids": [payload["evidence_units"][0]["unit_id"]]}],
        "uncertainties": uncertainties or [],
    }


class ScriptedClient:
    """Inject AIMessage responses while retaining the production provider parser."""

    def __init__(self, draft, review):
        self.draft = draft
        self.review = review
        self.calls = defaultdict(list)

    def invoke(self, messages):
        schema = json.loads(messages[0].content.split("\nJSON schema:\n", 1)[1])
        stage = {
            "Plan": "plan", "ModelDraft": "draft", "AnchoredCoverageReview": "review",
        }[schema["title"]]
        payload = json.loads(messages[1].content)
        # Copy message text now: the provider appends a repair instruction later.
        self.calls[stage].append({
            "schema": schema, "payload": payload,
            "messages": [message.content for message in messages],
        })
        if stage == "plan":
            output = {"queries": ["Dana inventory sheet"], "aspects": ["Dana's assignment"],
                      "rationale": "Retrieve the explicit assignment."}
        else:
            output = (self.draft if stage == "draft" else self.review)(
                payload, len(self.calls[stage]),
            )
        return AIMessage(
            content=json.dumps(output),
            usage_metadata={"input_tokens": 30, "output_tokens": 10, "total_tokens": 40},
            response_metadata={"finish_reason": "stop"},
        )


@contextmanager
def anchored_workflow(tmp_path, draft=answer_output, review=lambda *_: review_output()):
    client = ScriptedClient(draft, review)
    model = DeepSeekModel(
        Settings(_env_file=None, provider="deepseek", api_key="fixture-only", thinking="disabled"),
        client=client,
    )
    # Use production defaults: R2's opt-out flags must not mask review routing.
    assert model.review_contract == "anchored-issues-v2"
    assert model.review_all_replies is True
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="Anchored review", transcript=SOURCE))
    workflow = Workflow(store, model, tmp_path / "checkpoints.sqlite", max_context_chars=6000)
    try:
        yield store, meeting, workflow, client.calls
    finally:
        workflow.close()


def start(meeting, workflow):
    return workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question=QUESTION))


def events_for(store, run, name):
    return [event["data"] for event in store.list_events("local", run["run_id"])
            if event["event"] == name]


def stage_usage(run, stage):
    return [usage for usage in run["result"]["usage"] if usage["stage"] == stage]


def assert_private_response_not_persisted(tmp_path, store, workflow, run, marker):
    snapshot = workflow.graph.get_state(workflow._config("local", run["run_id"]))
    assert marker not in json.dumps(run)
    assert marker not in json.dumps(store.list_events("local", run["run_id"]))
    assert marker not in repr(snapshot)
    assert marker.encode() not in (tmp_path / "checkpoints.sqlite").read_bytes()


def assert_anchor_schema_repair(usage, *, failed):
    assert usage["outcome"] == ("failed" if failed else "completed")
    assert usage["requests"] == 2
    assert usage["schema_retries"] == 1
    assert usage["transport_retries"] == usage["truncation_retries"] == 0
    assert usage["input_tokens"] == 60
    assert usage["output_tokens"] == 20
    assert usage["schema_diagnostics"] == [{
        "error": "review_anchor_invalid", "observed_kind": None, "locked_kind": None,
        "answer_items": None, "action_items": None, "error_types": [],
    }] * (2 if failed else 1)
    if failed:
        assert usage["error_code"] == "MODEL_SCHEMA_INVALID"


@pytest.mark.parametrize("kind", ["answer", "clarify"])
def test_short_single_aspect_qa_and_clarification_are_reviewed(tmp_path, kind):
    def draft(payload, attempt):
        if kind == "answer":
            return answer_output(payload, attempt)
        return {"response": {"kind": "clarify", "clarification_question": "Which Dana do you mean?"}}

    with anchored_workflow(tmp_path, draft) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == "completed"
        assert len(SOURCE) < workflow.max_context_chars
        assert result["plan"]["aspects"] == ["Dana's assignment"]
        assert result["review_required"] is True
        assert result["response"]["kind"] == kind
        assert result["repair_count"] == 0
        assert len(calls["plan"]) == len(calls["draft"]) == len(calls["review"]) == 1
        payload = calls["review"][0]["payload"]
        assert payload["review_contract"] == "anchored-issues-v2"
        assert payload["question"] == QUESTION
        assert payload["draft"] == result["draft"]
        assert payload["response"] == result["response"]
        assert result["draft_history"][0]["coverage_review"] == result["coverage_review"]
        assert events_for(store, run, "coverage.checked") == [{"attempt": 1, **result["coverage_review"]}]
        assert all(usage["schema_retries"] == 0 for usage in result["usage"])
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("code", ["contradiction", "unsupported_claim", "citation_support", "correction_not_applied"])
def test_source_only_criticism_gets_schema_repair_without_content_repair(tmp_path, code):
    def review(_payload, attempt):
        if attempt == 1:
            return review_output({"code": code, "detail": PRIVATE_REVIEW,
                                  "assertion_quote": SOURCE_ONLY})
        return review_output()

    with anchored_workflow(tmp_path, review=review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == "completed"
        assert result["repair_count"] == 0
        assert len(calls["draft"]) == 1
        assert len(calls["review"]) == 2
        reviewed = calls["review"][0]["payload"]
        assert SOURCE_ONLY in reviewed["evidence"][0]["text"]
        assert SOURCE_ONLY in reviewed["draft"]["answer"][0]["citations"][0]["quote"]
        assert SOURCE_ONLY not in reviewed["draft"]["answer"][0]["text"]
        assert calls["review"][1]["payload"] == reviewed
        assert len(calls["review"][0]["messages"]) == 2
        assert len(calls["review"][1]["messages"]) == 3
        assert PRIVATE_REVIEW not in json.dumps(calls["review"][1]["messages"])
        assert_anchor_schema_repair(stage_usage(run, "review")[0], failed=False)
        assert len(result["draft_history"]) == len(events_for(store, run, "coverage.checked")) == 1
        assert result["coverage_review"]["issues"] == []
        assert result["validation_errors"] == []
        assert_private_response_not_persisted(tmp_path, store, workflow, run, PRIVATE_REVIEW)


def test_repeated_source_only_anchor_fails_explicitly_and_preserves_safe_usage(tmp_path):
    def review(*_):
        return review_output({"code": "contradiction", "detail": PRIVATE_REVIEW,
                              "assertion_quote": SOURCE_ONLY})

    with anchored_workflow(tmp_path, review=review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "failed"
        assert run["error"] == {"code": "WORKFLOW_EXECUTION_FAILED", "retryable": True}
        assert run["result"]["repair_count"] == 0
        assert len(calls["draft"]) == 1
        assert len(calls["review"]) == 2
        assert len(stage_usage(run, "review")) == 1
        assert_anchor_schema_repair(stage_usage(run, "review")[0], failed=True)
        assert events_for(store, run, "coverage.checked") == []
        assert events_for(store, run, "node.failed") == [{"node": "review", "code": "NODE_EXECUTION_FAILED"}]
        assert run["result"]["draft_history"][0]["coverage_review"] is None
        assert_private_response_not_persisted(tmp_path, store, workflow, run, PRIVATE_REVIEW)


@pytest.mark.parametrize("fixed", [False, True])
def test_incomplete_and_missing_aspects_cannot_reject_without_anchored_issues(tmp_path, fixed):
    def review(_payload, attempt):
        if fixed and attempt == 2:
            return review_output()
        return review_output(assessment="incomplete", missing_aspects=[PRIVATE_REVIEW])

    with anchored_workflow(tmp_path, review=review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == ("completed" if fixed else "failed")
        assert run["result"]["repair_count"] == 0
        assert len(calls["draft"]) == 1
        assert len(calls["review"]) == 2
        assert_anchor_schema_repair(stage_usage(run, "review")[0], failed=not fixed)
        assert len(events_for(store, run, "coverage.checked")) == int(fixed)
        assert_private_response_not_persisted(tmp_path, store, workflow, run, PRIVATE_REVIEW)


def test_insufficient_review_with_information_gaps_can_confirm_existing_abstention(tmp_path):
    gap = "The exact calendar date corresponding to Thursday"

    def draft(*_):
        return {"response": {"kind": "abstain", "missing_information": [gap]}}

    def review(*_):
        return review_output(assessment="insufficient", missing_aspects=[gap])

    with anchored_workflow(tmp_path, draft, review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == "insufficient_evidence"
        assert result["draft"]["insufficient_evidence"] is True
        assert result["response"]["kind"] == "abstain"
        assert result["response"]["missing_information"] == [gap]
        assert result["coverage_review"] == review_output(assessment="insufficient", missing_aspects=[gap])
        assert result["repair_count"] == 0
        assert result["validation_errors"] == []
        assert len(calls["draft"]) == len(calls["review"]) == 1
        assert calls["review"][0]["payload"]["draft"] == result["draft"]
        assert calls["review"][0]["payload"]["response"] == result["response"]
        assert stage_usage(run, "review")[0]["schema_retries"] == 0
        assert len(events_for(store, run, "coverage.checked")) == 1
        assert store.get_proposal("local", run["run_id"]) is None


def test_contradiction_anchored_to_delivered_uncertainty_repairs_content_once(tmp_path):
    uncertainty = "No inventory sheet has been assigned to Dana."
    issue = {"code": "contradiction", "detail": "The uncertainty conflicts with the explicit assignment.",
             "assertion_quote": uncertainty}

    def draft(payload, attempt):
        return answer_output(payload, uncertainties=[uncertainty] if attempt == 1 else [])

    def review(_payload, attempt):
        return review_output(*([issue] if attempt == 1 else []))

    with anchored_workflow(tmp_path, draft, review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == "completed"
        assert result["repair_count"] == 1
        assert len(calls["draft"]) == len(calls["review"]) == 2
        first, second = result["draft_history"]
        assert first["draft"]["uncertainties"] == [uncertainty]
        assert second["draft"]["uncertainties"] == []
        expected_issue = {**issue, "claim_index": None, "action_index": None, "requirement_quote": None}
        assert first["coverage_review"]["assessment"] == "incomplete"
        assert first["coverage_review"]["issues"] == [expected_issue]
        assert second["coverage_review"]["issues"] == []
        repair = calls["draft"][1]["payload"]
        assert repair["previous_draft"] == first["draft"]
        assert repair["previous_response"] == first["response"]
        assert repair["errors"] == ["coverage.incomplete", f"review.contradiction: {issue['detail']}"]
        assert result["validation_errors"] == []
        assert all(usage["schema_retries"] == 0 for usage in result["usage"])
        assert events_for(store, run, "coverage.checked") == [
            {"attempt": index, **record["coverage_review"]}
            for index, record in enumerate(result["draft_history"], start=1)
        ]


@pytest.mark.parametrize("malformed_response", [
    {"kind": [PRIVATE_DRAFT]}, {"kind": {"value": PRIVATE_DRAFT}}, {"kind": None},
    {"kind": 12}, {"kind": True}, [PRIVATE_DRAFT], PRIVATE_DRAFT, None,
])
@pytest.mark.parametrize("fixed", [False, True])
def test_malformed_response_kind_cannot_break_safe_diagnostics_or_leak_raw_output(
    tmp_path, malformed_response, fixed,
):
    def draft(payload, attempt):
        output = answer_output(payload)
        if not fixed or attempt == 1:
            output["response"] = malformed_response
            output["uncertainties"] = [PRIVATE_DRAFT]
        return output

    with anchored_workflow(tmp_path, draft) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == ("completed" if fixed else "failed")
        assert run["result"]["repair_count"] == 0
        assert len(calls["draft"]) == 2
        assert len(calls["review"]) == int(fixed)
        usage = stage_usage(run, "draft")[0]
        assert usage["outcome"] == ("completed" if fixed else "failed")
        assert usage["requests"] == 2
        assert usage["schema_retries"] == 1
        assert usage["input_tokens"] == 60
        assert usage["output_tokens"] == 20
        assert len(usage["schema_diagnostics"]) == (1 if fixed else 2)
        for diagnostic in usage["schema_diagnostics"]:
            assert diagnostic["error"] == "schema_validation"
            assert diagnostic["observed_kind"] is diagnostic["locked_kind"] is None
            assert diagnostic["answer_items"] == 1
            assert diagnostic["action_items"] is None
            assert diagnostic["error_types"] in (["literal_error"], ["model_type"])
        if not fixed:
            assert usage["error_code"] == "MODEL_SCHEMA_INVALID"
            assert events_for(store, run, "node.failed") == [{"node": "draft", "code": "NODE_EXECUTION_FAILED"}]
        assert PRIVATE_DRAFT not in json.dumps(calls["draft"][1]["messages"])
        assert_private_response_not_persisted(tmp_path, store, workflow, run, PRIVATE_DRAFT)


@pytest.mark.parametrize("diagnostic", [
    {"error": [], "observed_kind": {}, "locked_kind": [], "answer_items": True,
     "action_items": -1, "error_types": [[], {}, "PRIVATE_DIAGNOSTIC", "literal_error"]},
    {"error": {}, "observed_kind": ["answer"], "locked_kind": {"kind": "abstain"},
     "answer_items": 1.5, "action_items": 101, "error_types": "PRIVATE_DIAGNOSTIC"},
    {"error": "PRIVATE_DIAGNOSTIC", "observed_kind": "PRIVATE_DIAGNOSTIC", "locked_kind": False,
     "answer_items": "2", "action_items": {}, "error_types": None},
])
def test_safe_usage_filters_malformed_diagnostic_fields(diagnostic):
    diagnostic = {**diagnostic, "raw_response": "PRIVATE_DIAGNOSTIC"}
    safe = Workflow._safe_usage({"schema_diagnostics": [diagnostic]})
    assert safe == {"schema_diagnostics": [{
        "error": "schema_validation", "observed_kind": None, "locked_kind": None,
        "answer_items": None, "action_items": None,
        "error_types": ["literal_error"] if isinstance(diagnostic["error_types"], list) else [],
    }]}
    assert "PRIVATE_DIAGNOSTIC" not in json.dumps(safe)


@pytest.mark.parametrize("diagnostics", [None, "PRIVATE_DIAGNOSTIC", {}, 5, True])
def test_safe_usage_ignores_non_list_schema_diagnostics(diagnostics):
    assert Workflow._safe_usage({"schema_diagnostics": diagnostics}) == {}


def test_safe_usage_bounds_diagnostics_and_keeps_only_supported_values():
    diagnostic = {
        "error": "review_anchor_invalid", "observed_kind": "answer", "locked_kind": "abstain",
        "answer_items": 0, "action_items": 100, "error_types": ["value_error"] * 10,
        "input": "PRIVATE_DIAGNOSTIC",
    }
    safe = Workflow._safe_usage({"schema_diagnostics": [diagnostic] * 5})
    assert safe["schema_diagnostics"] == [{
        "error": "review_anchor_invalid", "observed_kind": "answer", "locked_kind": "abstain",
        "answer_items": 0, "action_items": 100, "error_types": ["value_error"] * 8,
    }] * 3
    assert Workflow._safe_usage({"schema_diagnostics": [None, "PRIVATE_DIAGNOSTIC", []]}) == {
        "schema_diagnostics": [],
    }
