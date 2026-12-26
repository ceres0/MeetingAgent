"""Codex uses the production structured contracts through an offline transport."""

import copy
import json

import pytest

from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.model_transport import ModelResponse, TransportError
from meeting_agent.provider import CodexModel, DeepSeekModel, FakeModel, ModelError, make_model
from meeting_agent.retrieval import chunk_transcript
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

ANSWER = "Dana will prepare the inventory sheet by 2026-10-08."
SOURCE_ONLY = "The display should resemble a television."
SOURCE = ANSWER + "\r\n" + SOURCE_ONLY + "\r\n"
SECRET = "private-codex-error-or-response-fixture"
PLAN = {"queries": ["Dana inventory sheet"], "aspects": ["Dana's assignment"],
        "rationale": "Find the confirmed assignment."}
REVIEW = {"assessment": "complete", "missing_aspects": [], "issues": [],
          "rationale": "The fixture answer is covered."}


def settings(**kwargs):
    return Settings(_env_file=None, provider="openai-codex", codex_model="codex-fixture", **kwargs)


def response(value, **metadata):
    return ModelResponse(
        value if isinstance(value, str) else json.dumps(value),
        {"input_tokens": 30, "output_tokens": 10, "raw_response": SECRET},
        {"finish_reason": "stop", "model": "resolved-codex-fixture", **metadata},
    )


class Responses:
    def __init__(self, *values):
        self.values = iter(values)
        self.calls = []

    def invoke(self, messages, *, schema):
        self.calls.append({"messages": [message.content for message in messages],
                           "schema": copy.deepcopy(schema)})
        value = next(self.values)
        if isinstance(value, Exception):
            raise value
        return value


def unit_payload(**kwargs):
    evidence = [chunk.model_dump() for chunk in chunk_transcript("meeting-1", SOURCE)]
    return {"question": "What is Dana's assignment?", "mode": "qa", "evidence": evidence,
            "evidence_units": build_evidence_units(evidence), **kwargs}


def answer(payload, *, unit_id=None):
    return {"response": {"kind": "answer"},
            "answer": [{"text": ANSWER,
                        "evidence_ids": [unit_id or payload["evidence_units"][0]["unit_id"]]}]}


def test_factory_selects_explicit_provider_without_initializing_other_backends(monkeypatch):
    calls = []

    def initialize(model, config):
        calls.append((type(model), config.provider))

    monkeypatch.setattr(CodexModel, "__init__", initialize)
    monkeypatch.setattr(DeepSeekModel, "__init__", initialize)
    assert isinstance(make_model(settings()), CodexModel)
    assert isinstance(make_model(Settings(_env_file=None, provider="deepseek")), DeepSeekModel)
    assert isinstance(make_model(Settings(_env_file=None, provider="fake")), FakeModel)
    assert calls == [(CodexModel, "openai-codex"), (DeepSeekModel, "deepseek")]
    with pytest.raises(ValueError, match="unsupported model provider"):
        make_model(settings().model_copy(update={"provider": "unknown"}))
    assert len(calls) == 2


def test_provider_initialization_failure_does_not_fall_back(monkeypatch):
    def unavailable(_model, _config):
        raise ValueError("CODEX_SDK_UNAVAILABLE")

    monkeypatch.setattr(CodexModel, "__init__", unavailable)
    with pytest.raises(ValueError, match="CODEX_SDK_UNAVAILABLE"):
        make_model(settings())


def test_plan_supplies_schema_and_repair_accumulates_usage_without_raw_responses():
    client = Responses(response(SECRET), response(PLAN))
    value, usage = CodexModel(settings(), client=client).complete("plan", {"question": "Dana?"})
    assert value == PLAN
    assert client.calls[0]["schema"]["title"] == "Plan"
    assert client.calls[1]["schema"] == client.calls[0]["schema"]
    assert usage["provider"] == "openai-codex" and usage["model"] == "resolved-codex-fixture"
    assert usage["configured_thinking"] is None and usage["effective_thinking"] is None
    assert usage["requests"] == 2 and usage["schema_retries"] == 1
    assert usage["input_tokens"] == 60 and usage["output_tokens"] == 20
    assert usage["finish_reasons"] == ["stop", "stop"]
    assert usage["schema_diagnostics"][0]["error"] == "schema_validation"
    assert SECRET not in json.dumps(usage) and SECRET not in json.dumps(client.calls)


def test_codex_evidence_ids_resolve_to_original_quotes_after_one_format_repair():
    payload = unit_payload()
    client = Responses(response(answer(payload, unit_id="unknown-unit")), response(answer(payload)))
    value, usage = CodexModel(settings(), client=client).complete("draft", payload)
    assert value["response"]["kind"] == "answer" and not value["insufficient_evidence"]
    assert value["answer"][0]["citations"] == [{
        "chunk_id": payload["evidence_units"][0]["chunk_id"], "quote": SOURCE,
    }]
    assert value["citation_selection"] == {
        "answer": [[payload["evidence_units"][0]["unit_id"]]], "actions": [],
    }
    projected = json.loads(client.calls[0]["messages"][1])
    assert "evidence" not in projected
    assert set(projected["evidence_units"][0]) == {"unit_id", "quote", "source_start"}
    assert projected["evidence_units"][0]["quote"] == SOURCE
    assert client.calls[0]["schema"]["title"] == "ModelDraft"
    assert "response.kind必须保持为answer" in client.calls[1]["messages"][-1]
    assert usage["requests"] == 2 and usage["schema_retries"] == 1


@pytest.mark.parametrize("kind", ["abstain", "clarify"])
def test_codex_schema_repair_cannot_change_recognized_reply_kind(kind):
    payload = unit_payload()
    initial = answer(payload)
    initial["response"] = {"kind": kind}
    client = Responses(response(initial), response(answer(payload)))
    with pytest.raises(ModelError) as raised:
        CodexModel(settings(), client=client).complete("draft", payload)
    assert raised.value.code == "MODEL_SCHEMA_INVALID"
    assert raised.value.usage["schema_retries"] == 1
    assert raised.value.usage["requests"] == len(client.calls) == 2
    assert raised.value.usage["schema_diagnostics"][-1]["error"] == "response_kind_changed"
    assert raised.value.usage["schema_diagnostics"][-1]["locked_kind"] == kind


@pytest.mark.parametrize("fixed", [False, True])
def test_codex_anchored_review_rejects_source_only_criticism(fixed):
    invalid = {**REVIEW, "issues": [{"code": "contradiction", "detail": SECRET,
                                    "claim_index": 0, "assertion_quote": SOURCE_ONLY}]}
    payload = {"question": "What is Dana's assignment?", "review_contract": "anchored-issues-v2",
               "draft": {"answer": [{"text": ANSWER, "citations": [{"quote": SOURCE}]}]},
               "response": {"kind": "answer"}, "evidence": [{"text": SOURCE}]}
    client = Responses(response(invalid), response(REVIEW if fixed else invalid))
    model = CodexModel(settings(), client=client)
    if fixed:
        value, usage = model.complete("review", payload)
        assert value == REVIEW
    else:
        with pytest.raises(ModelError) as raised:
            model.complete("review", payload)
        assert raised.value.code == "MODEL_SCHEMA_INVALID"
        usage = raised.value.usage
    assert client.calls[0]["schema"]["title"] == "AnchoredCoverageReview"
    assert usage["requests"] == len(client.calls) == 2 and usage["schema_retries"] == 1
    assert all(item["error"] == "review_anchor_invalid" for item in usage["schema_diagnostics"])
    assert SECRET not in json.dumps(usage) and SECRET not in json.dumps(client.calls)


def test_codex_transport_and_schema_retries_share_four_request_bound(monkeypatch):
    monkeypatch.setattr("meeting_agent.provider.time.sleep", lambda _: None)
    client = Responses(TransportError("PROVIDER_TRANSIENT_ERROR", transient=True), response("invalid"),
                       TransportError("PROVIDER_TRANSIENT_ERROR", transient=True), response(PLAN))
    value, usage = CodexModel(settings(), client=client).complete("plan", {})
    assert value == PLAN
    assert usage["requests"] == len(client.calls) == 4
    assert usage["transport_retries"] == 2 and usage["schema_retries"] == 1
    assert usage["truncation_retries"] == 0 and usage["unknown_usage"] is True
    assert usage["input_tokens"] == 60 and usage["output_tokens"] == 20


@pytest.mark.parametrize("transient", [False, True])
def test_codex_transport_errors_have_bounded_retries_and_keep_known_usage(monkeypatch, transient):
    monkeypatch.setattr("meeting_agent.provider.time.sleep", lambda _: None)
    error = TransportError("PROVIDER_TRANSIENT_ERROR" if transient else "PROVIDER_REQUEST_REJECTED",
                           transient=transient, usage_metadata={"input_tokens": 12, "output_tokens": 3,
                                                                "private_detail": SECRET})
    client = Responses(error, error)
    with pytest.raises(ModelError) as raised:
        CodexModel(settings(), client=client).complete("draft", {})
    usage = raised.value.usage
    expected = 2 if transient else 1
    assert usage["requests"] == len(client.calls) == expected
    assert usage["transport_retries"] == expected - 1
    assert usage["input_tokens"] == 12 * expected and usage["output_tokens"] == 3 * expected
    assert usage["unknown_usage"] is False and usage["schema_retries"] == 0
    assert SECRET not in json.dumps(usage)


def test_codex_unexpected_transport_error_is_sanitized_and_not_retried():
    client = Responses(RuntimeError(SECRET))
    with pytest.raises(ModelError) as raised:
        CodexModel(settings(), client=client).complete("plan", {})
    assert raised.value.code == "PROVIDER_CLIENT_ERROR"
    assert raised.value.usage["requests"] == len(client.calls) == 1
    assert raised.value.usage["unknown_usage"] is True
    assert SECRET not in str(raised.value) and SECRET not in json.dumps(raised.value.usage)


def test_codex_truncated_response_fails_without_deepseek_specific_recovery():
    client = Responses(response('{"answer":', finish_reason="length"))
    with pytest.raises(ModelError) as raised:
        CodexModel(settings(), client=client).complete("draft", unit_payload())
    usage = raised.value.usage
    assert raised.value.code == "MODEL_OUTPUT_TRUNCATED"
    assert usage["requests"] == len(client.calls) == 1 and usage["truncation_retries"] == 0
    assert usage["input_tokens"] == 30 and usage["output_tokens"] == 10


@pytest.mark.parametrize("kind", ["answer", "actions"])
def test_codex_workflow_runs_plan_grounded_draft_and_anchored_review_without_executing_actions(tmp_path, kind):
    calls = []

    class WorkflowClient:
        def invoke(self, messages, *, schema):
            payload = json.loads(messages[1].content)
            calls.append((schema["title"], payload))
            if schema["title"] == "Plan":
                return response(PLAN)
            if schema["title"] == "ModelDraft":
                if kind == "answer":
                    return response(answer(payload))
                return response({"response": {"kind": "actions"}, "actions": [{
                    "title": "Prepare the inventory sheet", "owner": "Dana", "due_date": "2026-10-08",
                    "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
                }]})
            assert schema["title"] == "AnchoredCoverageReview"
            assert payload["review_contract"] == "anchored-issues-v2"
            return response(REVIEW)

    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="Codex fixture", transcript=SOURCE,
                                                        meeting_date="2026-10-07"))
    model = CodexModel(settings(), client=WorkflowClient())
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite")
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                                            question="What is Dana's assignment?",
                                            mode="qa" if kind == "answer" else "actions"))
        assert run["status"] == ("completed" if kind == "answer" else "awaiting_approval")
        result = run["result"]
        assert [name for name, _ in calls] == ["Plan", "ModelDraft", "AnchoredCoverageReview"]
        assert result["response"]["kind"] == kind
        assert result["validation_errors"] == [] and result["repair_count"] == 0
        assert result["review_required"] is True and result["coverage_review"]["issues"] == []
        assert result["draft"][kind][0]["citations"][0]["quote"] == SOURCE
        assert all(usage["provider"] == "openai-codex" for usage in result["usage"])
        assert all(usage["requests"] == 1 for usage in result["usage"])
        assert store.list_tasks("local") == []
        proposal = store.get_proposal("local", run["run_id"])
        if kind == "answer":
            assert proposal is None
        else:
            assert proposal["status"] == "pending"
        assert SECRET not in json.dumps(run)
        assert SECRET not in json.dumps(store.list_events("local", run["run_id"]))
    finally:
        flow.close()
