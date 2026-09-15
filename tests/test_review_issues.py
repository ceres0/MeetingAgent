"""Review-issue wire/workflow contracts, never semantic model-quality scores.

All model responses below are explicit fixtures transported through the production
ChatOpenAI client. Generic source excerpts keep the tests offline and independent
of evaluation answers or a local meeting corpus.
"""

import json
from collections import defaultdict
from contextlib import contextmanager

import httpx
import pytest
from langchain_openai import ChatOpenAI

from meeting_agent.config import Settings
from meeting_agent.provider import DeepSeekModel, ModelError
from meeting_agent.schemas import MeetingInput, ModelCoverageReview, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

CORRECTION_SOURCE = (
    "[00:00:01] Dana: Yes, we can dispatch the sample kits on Tuesday.\r\n"
    "[00:00:05] Lee: No. Do not dispatch on Tuesday. Dana will prepare the inventory "
    "sheet by Thursday; dispatch will be scheduled after sign-off.\r\n"
)
ACTION_SOURCE = (
    "[00:00:01] Lee: Dana will deliver one inventory sheet by Thursday, covering "
    "the sample counts and storage locations. These are sections of the same sheet.\n"
)


def review_output(*issues, assessment="complete", missing_aspects=None):
    return {"assessment": assessment, "missing_aspects": missing_aspects or [],
            "rationale": "Explicit fixture review.", "issues": list(issues)}


def claim(payload, text):
    return {"response": {"kind": "answer"}, "answer": [{
        "text": text, "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
    }]}


@contextmanager
def wire_model(respond):
    """Exercise SDK serialization, dynamic validation and provider retry ownership."""
    calls = defaultdict(list)

    def handle(request):
        body = json.loads(request.content)
        schema = json.loads(body["messages"][0]["content"].split("\nJSON schema:\n", 1)[1])
        stage = {"Plan": "plan", "ModelDraft": "draft", "CoverageReview": "review",
                 "ModelCoverageReview": "review"}[schema["title"]]
        payload = json.loads(body["messages"][1]["content"])
        calls[stage].append({"body": body, "payload": payload, "schema": schema})
        output = respond(stage, payload, len(calls[stage]))
        return httpx.Response(200, json={
            "id": f"fixture-{stage}-{len(calls[stage])}", "object": "chat.completion",
            "created": 0, "model": "fixture-only",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(output)},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        })

    config = Settings(_env_file=None, provider="deepseek", api_key="fixture-only", thinking="disabled")
    model = DeepSeekModel(config)
    # These fixtures exercise the retained R2 contract; R3 anchor checks are
    # covered separately and must not silently rewrite the historical fixtures.
    model.review_contract = "issues-v1"
    model.review_all_replies = False
    params = model.client.bound.model_dump(exclude={"client", "async_client", "root_client", "root_async_client"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        model.client = ChatOpenAI(**params, api_key="fixture-only", http_client=client).bind(**model.client.kwargs)
        yield model, calls


@contextmanager
def issue_workflow(tmp_path, draft, review, *, transcript=CORRECTION_SOURCE, max_context_chars=6000):
    def respond(stage, payload, attempt):
        if stage == "plan":
            return {"queries": ["Dana sample inventory dispatch"],
                    "aspects": ["final decision", "specific arrangement"],
                    "rationale": "Retrieve the source arrangements."}
        return (draft if stage == "draft" else review)(payload, attempt)

    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="Review contract", transcript=transcript))
    with wire_model(respond) as (model, calls):
        workflow = Workflow(store, model, tmp_path / "checkpoints.sqlite", max_context_chars=max_context_chars)
        try:
            yield store, meeting, workflow, calls
        finally:
            workflow.close()


def start(meeting, workflow, *, mode="qa"):
    return workflow.start("local", RunRequest(
        meeting_id=meeting["meeting_id"], mode=mode,
        question="Explain the final decision and the specific arrangement for Dana's samples.",
    ))


def coverage_events(store, run):
    return [event["data"] for event in store.list_events("local", run["run_id"])
            if event["event"] == "coverage.checked"]


def test_complete_with_correction_issues_repairs_once_and_preserves_structured_audit(tmp_path):
    issues = [
        {"code": "correction_not_applied", "detail": "Apply the later explicit no to Tuesday dispatch.", "claim_index": 0},
        {"code": "contradiction", "detail": "The asserted dispatch approval conflicts with the later instruction.", "claim_index": 0},
        {"code": "missing_required", "detail": "Include Dana's inventory sheet and the sign-off dependency."},
    ]

    def draft(payload, attempt):
        text = ("Dispatch the sample kits on Tuesday." if attempt == 1 else
                "Do not dispatch on Tuesday. Dana will prepare the inventory sheet by Thursday; dispatch follows sign-off.")
        return claim(payload, text)

    def review(_, attempt):
        return review_output(*(issues if attempt == 1 else []))

    with issue_workflow(tmp_path, draft, review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "completed"
        result = run["result"]
        assert result["repair_count"] == 1
        assert len(calls["draft"]) == len(calls["review"]) == 2
        assert all(call["payload"]["review_contract"] == "issues-v1" for call in calls["review"])
        assert calls["review"][0]["schema"]["title"] == "ModelCoverageReview"
        history = result["draft_history"]
        expected = ModelCoverageReview.model_validate(review_output(*issues)).model_dump()
        expected["assessment"] = "incomplete"
        assert history[0]["coverage_review"] == expected
        assert history[1]["coverage_review"]["issues"] == []
        assert result["coverage_review"] == history[1]["coverage_review"]
        assert coverage_events(store, run) == [
            {"attempt": 1, **expected}, {"attempt": 2, **history[1]["coverage_review"]},
        ]
        assert all(set(issue) == {"code", "detail", "claim_index", "action_index"}
                   for issue in expected["issues"])
        repair = calls["draft"][1]["payload"]
        assert repair["errors"] == ["coverage.incomplete", *(
            f"review.{issue['code']}: {issue['detail']}" for issue in issues)]
        assert repair["previous_draft"] == history[0]["draft"]
        assert repair["previous_response"] == history[0]["response"]
        selected_id = calls["draft"][0]["payload"]["evidence_units"][0]["unit_id"]
        for record in history:
            assert record["response"]["kind"] == "answer"
            assert record["citation_selection"] == {"answer": [[selected_id]], "actions": []}
            assert record["draft"]["answer"][0]["citations"][0]["quote"] == CORRECTION_SOURCE
        assert result["validation_errors"] == []
        assert all(usage["schema_retries"] == 0 for usage in result["usage"])
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("fixed", [False, True])
def test_task_scope_issue_has_one_repair_before_review_or_approval(tmp_path, fixed):
    issue = {"code": "task_scope", "detail": "Keep counts and locations inside the single inventory-sheet deliverable.",
             "action_index": 1}

    def draft(payload, attempt):
        titles = (["Deliver one inventory sheet covering sample counts and storage locations"]
                  if fixed and attempt == 2 else ["List sample counts", "List storage locations"])
        return {"response": {"kind": "actions"}, "actions": [{
            "title": title, "owner": "Dana", "due_date": "Thursday",
            "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
        } for title in titles]}

    def review(_, attempt):
        return review_output(*([] if fixed and attempt == 2 else [issue]))

    # A longer meeting triggers the production review gate for actions while
    # retrieval can retain the complete, short task instruction.
    transcript = ACTION_SOURCE + "Other: Room logistics and unrelated housekeeping.\n" * 30
    with issue_workflow(tmp_path, draft, review, transcript=transcript, max_context_chars=400) as (store, meeting, workflow, calls):
        run = start(meeting, workflow, mode="actions")
        assert run["status"] == ("awaiting_approval" if fixed else "needs_review")
        result = run["result"]
        assert result["repair_count"] == 1
        assert len(calls["draft"]) == len(calls["review"]) == 2
        history = result["draft_history"]
        assert len(history) == 2
        assert history[0]["coverage_review"]["issues"][0]["action_index"] == 1
        assert history[0]["coverage_review"]["issues"][0]["detail"] == issue["detail"]
        assert [event["issues"] for event in coverage_events(store, run)] == [
            record["coverage_review"]["issues"] for record in history]
        assert all(record["response"]["kind"] == "actions" for record in history)
        for record in history:
            for action, ids in zip(record["draft"]["actions"], record["citation_selection"]["actions"], strict=True):
                assert ids
                assert action["owner"] == "Dana" and action["due_date"] == "Thursday"
                assert ACTION_SOURCE.strip() in action["citations"][0]["quote"]
        proposal = store.get_proposal("local", run["run_id"])
        if fixed:
            assert len(result["draft"]["actions"]) == 1
            assert proposal["status"] == "pending"
            assert result["validation_errors"] == []
        else:
            assert proposal is None
            assert result["validation_errors"] == ["coverage.incomplete", f"review.task_scope: {issue['detail']}"]
            assert history[0]["coverage_review"] == history[1]["coverage_review"]
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("assessment,expected_status,repairs", [
    ("complete", "completed", 0),
    ("incomplete", "completed", 1),
    ("insufficient", "needs_review", 0),
])
def test_legacy_review_without_issues_retains_coverage_behavior(tmp_path, assessment, expected_status, repairs):
    def review(_, attempt):
        return {"assessment": assessment if attempt == 1 else "complete",
                "missing_aspects": ["specific arrangement"] if assessment == "incomplete" and attempt == 1 else [],
                "rationale": "Legacy format without an issues field."}

    with issue_workflow(tmp_path, lambda payload, _: claim(payload, "Dana will prepare the inventory sheet by Thursday."), review) as (_, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == expected_status
        assert run["result"]["repair_count"] == repairs
        assert len(calls["draft"]) == len(calls["review"]) == repairs + 1
        assert all(record["coverage_review"]["issues"] == [] for record in run["result"]["draft_history"])
        assert all(usage["schema_retries"] == 0 for usage in run["result"]["usage"])
        if repairs:
            assert calls["draft"][1]["payload"]["errors"] == ["coverage.incomplete", "specific arrangement"]


@pytest.mark.parametrize("kind,assessment,expected_status", [
    ("clarify", "complete", "completed"),
    ("abstain", "insufficient", "insufficient_evidence"),
])
def test_review_contract_retains_typed_no_assertion_replies(tmp_path, kind, assessment, expected_status):
    response = ({"kind": "clarify", "clarification_question": "Which sample batch do you mean?"}
                if kind == "clarify" else {"kind": "abstain", "missing_information": ["The exact dispatch date"]})

    with issue_workflow(tmp_path, lambda *_: {"response": response},
                        lambda *_: review_output(assessment=assessment)) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == expected_status
        assert result["response"]["kind"] == kind
        assert result["draft"]["answer"] == result["draft"]["actions"] == []
        assert result["citation_selection"] == {"answer": [], "actions": []}
        assert result["draft_history"][0]["response"] == result["response"]
        assert calls["review"][0]["payload"]["response"] == result["response"]
        assert result["repair_count"] == 0
        assert len(calls["review"]) == 1
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []


def test_insufficient_review_with_issue_does_not_silently_accept_abstention(tmp_path):
    response = {"kind": "abstain", "missing_information": ["Whether anyone must prepare an inventory sheet"]}
    issue = {"code": "contradiction", "detail": "The stated information gap conflicts with Dana's explicit arrangement."}
    with issue_workflow(tmp_path, lambda *_: {"response": response},
                        lambda *_: review_output(issue, assessment="insufficient")) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        result = run["result"]
        assert run["status"] == "needs_review"
        assert result["repair_count"] == 0
        assert len(calls["draft"]) == len(calls["review"]) == 1
        assert result["response"]["kind"] == "abstain"
        assert result["draft"]["answer"] == result["draft"]["actions"] == []
        assert result["validation_errors"] == ["coverage.insufficient", f"review.contradiction: {issue['detail']}"]
        assert result["coverage_review"] == result["draft_history"][0]["coverage_review"]
        assert coverage_events(store, run) == [{"attempt": 1, **result["coverage_review"]}]
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("field,group", [("claim_index", "answer"), ("action_index", "actions")])
@pytest.mark.parametrize("fixed", [False, True])
def test_provider_retries_out_of_range_issue_index_only_once(field, group, fixed):
    def respond(stage, payload, attempt):
        assert stage == "review"
        return review_output({"code": "contradiction", "detail": "Review the indexed assertion.",
                              field: 0 if fixed and attempt == 2 else 1})

    payload = {"review_contract": "issues-v1", "draft": {"answer": [], "actions": [], group: [{}]}}
    with wire_model(respond) as (model, calls):
        if fixed:
            output, usage = model.complete("review", payload)
            assert output["issues"][0][field] == 0
        else:
            with pytest.raises(ModelError) as raised:
                model.complete("review", payload)
            assert raised.value.code == "MODEL_SCHEMA_INVALID"
            usage = raised.value.usage
        assert len(calls["review"]) == 2
        assert calls["review"][0]["payload"] == calls["review"][1]["payload"] == payload
        assert len(calls["review"][1]["body"]["messages"]) == 3
        assert usage["schema_retries"] == 1
        assert usage["requests"] == 2
        assert usage["input_tokens"] == 60
        assert usage["output_tokens"] == 20
        assert usage["transport_retries"] == 0


@pytest.mark.parametrize("field", ["claim_index", "action_index"])
def test_provider_rejects_issue_index_when_typed_reply_has_no_assertions(field):
    output = review_output({"code": "unresolved_reference", "detail": "The requested referent is ambiguous.", field: 0})
    with wire_model(lambda *_: output) as (model, calls):
        with pytest.raises(ModelError) as raised:
            model.complete("review", {"review_contract": "issues-v1", "response": {"kind": "clarify"},
                                      "draft": {"answer": [], "actions": []}})
        assert raised.value.code == "MODEL_SCHEMA_INVALID"
        assert raised.value.usage["schema_retries"] == 1
        assert len(calls["review"]) == 2


def test_provider_legacy_review_contract_does_not_require_issue_fields():
    output = {"assessment": "complete", "missing_aspects": [], "rationale": "Legacy review."}
    with wire_model(lambda *_: output) as (model, calls):
        data, usage = model.complete("review", {"draft": {"answer": [], "actions": []}})
        assert data == output
        assert calls["review"][0]["schema"]["title"] == "CoverageReview"
        assert usage["schema_retries"] == 0
