"""Real workflow/provider wire regressions; HTTP model responses are fixtures.

These establish source/intent/approval contracts, not semantic model quality.
Historical short source excerpts are embedded so CI needs no local corpus.
"""

import json
from collections import defaultdict
from contextlib import contextmanager

import httpx
import pytest
from langchain_openai import ChatOpenAI

from meeting_agent.config import Settings
from meeting_agent.provider import DeepSeekModel
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

PRICE_SOURCE = (
    "[00:42:15] Project Manager: and that that now twelve Euros is the is is the price,\r\n"
    "[00:42:16] Marketing Expert: Mm.\r\n"
    "[00:42:19] Marketing Expert: Yep.\r\n"
    "[00:42:20] Project Manager: okay.\r\n"
    "[00:42:21] Marketing Expert: Okay. Well\r\n"
    "[00:42:21] Project Manager: My m my supervisor will be glad that it's fifty cents cheaper than he expected.\r\n"
)
MARKETING_SOURCE = (
    "[00:20:42] Marketing Expert: Um for m for me uh the Marketing Expert, the user requirements uh specification, do I need to think as a user,\n"
    "[00:20:49] Marketing Expert: a as a a a only the looks and the\n"
    "[00:20:51] UI Designer: No,\n"
    "[00:20:52] UI Designer: what you want to do with it.\n"
    "[00:20:53] Project Manager: Yeah,\n"
    "[00:20:53] Project Manager: I think this if you you have to n know if it's for s a T_V_, a D_V_D_ player, all that things.\n"
    "[00:20:59] Marketing Expert: Okay. Yeah,\n"
    "[00:20:59] Project Manager: Also from a user, but all these things together.\n"
    "[00:21:01] Marketing Expert: it's also about strength and uh for everything uh.\n"
    "[00:21:02] Project Manager: Yeah, everything.\n"
    "[00:21:03] UI Designer: Yeah,\n"
    "[00:21:03] UI Designer: I also wrote down some stuff\n"
    "[00:21:05] UI Designer: that you want on a\n"
    "[00:21:05] Project Manager: Yeah,\n"
    "[00:21:05] Project Manager: no maybe not not uh,\n"
    "[00:21:07] Project Manager: that's not a f that's something for for for yeah.\n"
    "[00:21:10] UI Designer: Technical fun fu\n"
    "[00:21:11] Project Manager: That's not for you.\n"
    "[00:21:13] Marketing Expert: Okay.\n"
    "[00:21:13] Project Manager: Just if\n"
    "[00:21:14] Project Manager: what's in the market,\n"
    "[00:21:15] Project Manager: what's normal,\n"
    "[00:21:16] Project Manager: uh what kind of uh buttons do you have.\n"
)


def wire_answer(payload, *, text="The accepted price was twelve Euros.", ids=None):
    if ids is None:
        ids = [payload["evidence_units"][0]["unit_id"]]
    return {"response": {"kind": "answer"}, "answer": [{"text": text, "evidence_ids": ids}]}


def wire_clarify(question="Which teacher do you mean, Teacher Zhang or Teacher Li?"):
    return {"response": {"kind": "clarify", "clarification_question": question,
                         "clarification_options": ["Teacher Zhang", "Teacher Li"],
                         "missing_information": ["The referent of that teacher"]}}


def wire_abstain():
    return {"response": {"kind": "abstain", "missing_information": ["The exact calendar date"]}}


@contextmanager
def http_workflow(tmp_path, transcript, draft, *, query="price", aspects=None, review=None):
    """Use production ChatOpenAI serialization and provider parsing over MockTransport."""
    calls = defaultdict(list)

    def handle(request):
        body = json.loads(request.content)
        messages = body["messages"]
        schema = json.loads(messages[0]["content"].split("\nJSON schema:\n", 1)[1])
        stage = {"Plan": "plan", "ModelDraft": "draft", "CoverageReview": "review",
                 "ModelCoverageReview": "review", "AnchoredCoverageReview": "review"}[schema["title"]]
        payload = json.loads(messages[1]["content"])
        calls[stage].append({"body": body, "payload": payload})
        attempt = len(calls[stage])
        if stage == "plan":
            output = {"queries": [query], "aspects": aspects or [], "rationale": "Find source evidence."}
        elif stage == "draft":
            output = draft(payload, attempt)
        else:
            output = review(payload, attempt) if review else {
                "assessment": "complete", "missing_aspects": [], "rationale": "Fixture review."}
        return httpx.Response(200, json={
            "id": f"fixture-{stage}-{attempt}", "object": "chat.completion", "created": 0,
            "model": "fixture-flash",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(output)},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        })

    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="Contract regression", transcript=transcript))
    config = Settings(_env_file=None, provider="deepseek", api_key="fixture-only", thinking="disabled")
    model = DeepSeekModel(config)
    # Preserve the R1 wire/repair fixture protocol. Native R3 all-reply/anchor
    # behavior has dedicated integration tests.
    model.review_contract = "issues-v1"
    model.review_all_replies = False
    params = model.client.bound.model_dump(exclude={"client", "async_client", "root_client", "root_async_client"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        model.client = ChatOpenAI(**params, api_key="fixture-only", http_client=client).bind(**model.client.kwargs)
        workflow = Workflow(store, model, tmp_path / "checkpoints.sqlite")
        try:
            yield store, meeting, workflow, calls
        finally:
            workflow.close()


def start(meeting, workflow, question="What is the accepted price?", *, mode="qa"):
    return workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question=question, mode=mode))


def test_is1000d_repeated_is_and_timestamp_quotes_are_exact_through_real_http_workflow(tmp_path):
    with http_workflow(tmp_path, PRICE_SOURCE, lambda payload, _: wire_answer(payload)) as (store, meeting, workflow, calls):
        assert workflow.model.uses_evidence_units is True
        run = start(meeting, workflow)
        assert run["status"] == "completed"
        result = run["result"]
        assert result["response"]["kind"] == "answer"
        quote = result["draft"]["answer"][0]["citations"][0]["quote"]
        assert quote == PRICE_SOURCE
        assert "is the is is the price" in quote
        assert "[00:42:15]" in quote and "\r\n" in quote
        assert result["validation_errors"] == []
        assert result["repair_count"] == 0
        assert len(calls["draft"]) == 1
        assert store.list_tasks("local") == []


def test_http_model_sees_only_source_unit_projection_without_duplicate_context_or_gold(tmp_path):
    with http_workflow(tmp_path, PRICE_SOURCE, lambda payload, _: wire_answer(payload)) as (_, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "completed"
        payload = calls["draft"][0]["payload"]
        assert "evidence" not in payload
        assert set(payload) <= {"question", "mode", "errors", "aspects", "previous_draft",
                               "evidence_units", "previous_response", "required_response_kind", "request_context"}
        assert payload["request_context"] == {"conversation_history_available": False}
        assert all(set(unit) == {"unit_id", "quote", "source_start"} for unit in payload["evidence_units"])
        assert "".join(unit["quote"] for unit in payload["evidence_units"]) == PRICE_SOURCE
        assert sum(len(unit["quote"]) for unit in payload["evidence_units"]) == len(PRICE_SOURCE)
        assert not {"gold", "gold_answer", "expected_facts", "rubric", "case_id"} & set(payload)
        schema = json.loads(calls["draft"][0]["body"]["messages"][0]["content"].split("\nJSON schema:\n", 1)[1])
        assert "evidence_ids" in schema["$defs"]["ModelClaim"]["properties"]
        assert "citations" not in schema["$defs"]["ModelClaim"]["properties"]


def test_unknown_evidence_id_gets_exactly_one_schema_repair_and_retains_selection(tmp_path):
    def draft(payload, attempt):
        return wire_answer(payload, ids=["eu_outside_this_context"] if attempt == 1 else None)

    with http_workflow(tmp_path, PRICE_SOURCE, draft) as (_, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "completed"
        assert len(calls["draft"]) == 2
        usage = next(item for item in run["result"]["usage"] if item["stage"] == "draft")
        assert usage["schema_retries"] == 1
        assert usage["requests"] == 2
        assert usage["input_tokens"] == 60
        assert usage["output_tokens"] == 20
        assert run["result"]["repair_count"] == 0  # Provider schema retry, not graph repair.
        selected = calls["draft"][1]["payload"]["evidence_units"][0]["unit_id"]
        assert run["result"]["citation_selection"] == {"answer": [[selected]], "actions": []}
        assert run["result"]["draft_history"][0]["citation_selection"] == run["result"]["citation_selection"]
        assert "response.kind必须保持为answer" in calls["draft"][1]["body"]["messages"][-1]["content"]


def test_persistently_unknown_id_fails_after_two_requests_without_assertions_or_tasks(tmp_path):
    with http_workflow(tmp_path, PRICE_SOURCE, lambda payload, _: wire_answer(payload, ids=["foreign"])) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "failed"
        assert len(calls["draft"]) == 2
        assert run["result"]["usage"][-1]["error_code"] == "MODEL_SCHEMA_INVALID"
        assert run["result"].get("draft", {}).get("answer", []) == []
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("kind", ["abstain", "clarify"])
def test_schema_repair_cannot_flip_abstention_or_clarification_to_answer(tmp_path, kind):
    def draft(payload, attempt):
        if attempt == 1:
            # The response intent is recognizable, but incompatible assertions
            # require format repair; changing intent must not evade that check.
            response = wire_abstain() if kind == "abstain" else wire_clarify()
            return {**response, "answer": wire_answer(payload)["answer"]}
        return wire_answer(payload)

    with http_workflow(tmp_path, PRICE_SOURCE, draft) as (store, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "failed"
        assert len(calls["draft"]) == 2
        assert run["result"]["usage"][-1]["error_code"] == "MODEL_SCHEMA_INVALID"
        assert f"response.kind必须保持为{kind}" in calls["draft"][1]["body"]["messages"][-1]["content"]
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("kind,expected_status", [("abstain", "insufficient_evidence"), ("clarify", "completed")])
def test_schema_repair_can_remove_incompatible_assertions_without_changing_kind(tmp_path, kind, expected_status):
    def draft(payload, attempt):
        output = wire_abstain() if kind == "abstain" else wire_clarify()
        return {**output, "answer": wire_answer(payload)["answer"]} if attempt == 1 else output

    with http_workflow(tmp_path, PRICE_SOURCE, draft) as (_, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == expected_status
        assert run["result"]["response"]["kind"] == kind
        assert run["result"]["draft"]["answer"] == []
        assert len(calls["draft"]) == 2


@pytest.mark.parametrize("malformed_response", [["answer"], "answer", 42])
def test_malformed_response_shape_is_repaired_once_instead_of_crashing_parser(tmp_path, malformed_response):
    def draft(payload, attempt):
        return {"response": malformed_response} if attempt == 1 else wire_answer(payload)

    with http_workflow(tmp_path, PRICE_SOURCE, draft) as (_, meeting, workflow, calls):
        run = start(meeting, workflow)
        assert run["status"] == "completed"
        assert len(calls["draft"]) == 2
        assert run["result"]["usage"][-1]["schema_retries"] == 1


def test_typed_clarification_is_visible_completed_and_creates_no_proposal(tmp_path):
    text = "Teacher Zhang discussed production prices. Teacher Li discussed production dates."
    with http_workflow(tmp_path, text, lambda *_: wire_clarify(), query="Teacher") as (store, meeting, workflow, _):
        run = start(meeting, workflow, "What did that teacher agree to do?", mode="actions")
        assert run["status"] == "completed"
        result = run["result"]
        assert result["response"]["kind"] == "clarify"
        assert "Which teacher" in result["response"]["clarification_question"]
        assert result["draft"]["answer"] == result["draft"]["actions"] == []
        assert result["draft"]["insufficient_evidence"] is False
        assert result["validation_errors"] == []
        assert result["draft_history"][0]["response"] == result["response"]
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []


def test_typed_abstention_has_consistent_status_and_missing_information(tmp_path):
    text = "A: The launch date remains undecided."
    with http_workflow(tmp_path, text, lambda *_: wire_abstain(), query="date") as (store, meeting, workflow, _):
        run = start(meeting, workflow, "What is the exact launch date?")
        assert run["status"] == "insufficient_evidence"
        assert run["result"]["response"]["kind"] == "abstain"
        assert run["result"]["response"]["missing_information"] == ["The exact calendar date"]
        assert run["result"]["draft"]["insufficient_evidence"] is True
        assert run["result"]["draft"]["answer"] == []
        assert run["result"]["validation_errors"] == []
        assert store.list_tasks("local") == []


def test_named_referent_positive_control_can_answer_without_forced_clarification(tmp_path):
    text = "Teacher Zhang will prepare the production report. Teacher Li will audit the budget."
    with http_workflow(tmp_path, text, lambda payload, _: wire_answer(payload, text="Teacher Zhang will prepare the production report."), query="Teacher Zhang") as (_, meeting, workflow, _):
        run = start(meeting, workflow, "What will Teacher Zhang do?")
        assert run["status"] == "completed"
        assert run["result"]["response"]["kind"] == "answer"
        assert run["result"]["draft"]["answer"]
        assert run["result"]["response"]["clarification_question"] is None


def test_ts3004a_timestamps_and_asr_repetitions_survive_action_citations_pending_approval(tmp_path):
    def draft(payload, _):
        return {"response": {"kind": "actions"}, "actions": [{
            "title": "Specify user requirements for devices and market needs", "owner": "Marketing Expert",
            "due_date": None, "evidence_ids": [unit["unit_id"] for unit in payload["evidence_units"]],
        }]}

    with http_workflow(tmp_path, MARKETING_SOURCE, draft, query="Marketing Expert user requirements market devices") as (store, meeting, workflow, _):
        run = start(meeting, workflow, "Draft only the Marketing Expert user-requirements task; leave the calendar date empty.", mode="actions")
        assert run["status"] == "awaiting_approval"
        assert run["result"]["response"]["kind"] == "actions"
        actions = run["result"]["draft"]["actions"]
        assert len(actions) == 1
        assert actions[0]["owner"] == "Marketing Expert"
        assert actions[0]["due_date"] is None
        quotes = [citation["quote"] for citation in actions[0]["citations"]]
        assert "".join(quotes) == MARKETING_SOURCE
        assert "[00:20:42]" in quotes[0]
        assert "you you have to n know" in "".join(quotes)
        assert store.get_proposal("local", run["run_id"])["status"] == "pending"
        assert store.list_tasks("local") == []


def test_action_owner_and_due_date_are_grounded_before_waiting_for_approval(tmp_path):
    text = "王敏：行动：补充回归测试；负责人：王敏；截止：周五。\r\n"

    def draft(payload, _):
        return {"response": {"kind": "actions"}, "actions": [{
            "title": "补充回归测试", "owner": "王敏", "due_date": "周五",
            "evidence_ids": [payload["evidence_units"][0]["unit_id"]],
        }]}

    with http_workflow(tmp_path, text, draft, query="行动 负责人 截止") as (store, meeting, workflow, _):
        run = start(meeting, workflow, "提取行动、负责人和截止时间", mode="actions")
        assert run["status"] == "awaiting_approval"
        assert run["result"]["validation_errors"] == []
        action = run["result"]["draft"]["actions"][0]
        assert action["owner"] == "王敏" and action["due_date"] == "周五"
        assert action["citations"][0]["quote"] == text
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("kind", ["abstain", "clarify"])
def test_graph_coverage_repair_retains_previous_response_and_locked_intent(tmp_path, kind):
    def review(_, attempt):
        return {"assessment": "incomplete" if attempt == 1 else "complete",
                "missing_aspects": ["Make the missing information explicit"] if attempt == 1 else [],
                "rationale": "Fixture requires one wording repair."}

    output = wire_abstain() if kind == "abstain" else wire_clarify()
    with http_workflow(tmp_path, PRICE_SOURCE, lambda *_: output, aspects=["price", "date"], review=review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow, "Explain the price and the date.")
        assert run["status"] == ("insufficient_evidence" if kind == "abstain" else "completed")
        assert len(calls["draft"]) == 2
        history = run["result"]["draft_history"]
        assert len(history) == 2
        repair_payload = calls["draft"][1]["payload"]
        assert repair_payload["previous_response"] == history[0]["response"]
        assert repair_payload["previous_draft"] == history[0]["draft"]
        assert repair_payload["required_response_kind"] == kind
        assert history[0]["coverage_review"]["assessment"] == "incomplete"
        assert history[0]["coverage_review"]["missing_aspects"] == ["Make the missing information explicit"]
        assert repair_payload["errors"] == ["coverage.incomplete", "Make the missing information explicit"]
        assert all(record["response"]["kind"] == kind for record in history)
        assert all(record["citation_selection"] == {"answer": [], "actions": []} for record in history)
        assert store.list_tasks("local") == []


@pytest.mark.parametrize("kind", ["abstain", "clarify"])
def test_graph_repair_cannot_override_a_previous_no_assertion_response_kind(tmp_path, kind):
    def draft(payload, attempt):
        if attempt == 1:
            return wire_abstain() if kind == "abstain" else wire_clarify()
        return wire_answer(payload)

    def review(*_):
        return {"assessment": "incomplete", "missing_aspects": ["Explain missing information"],
                "rationale": "Fixture wording repair."}

    with http_workflow(tmp_path, PRICE_SOURCE, draft, aspects=["price", "date"], review=review) as (store, meeting, workflow, calls):
        run = start(meeting, workflow, "Explain the price and the date.")
        assert run["status"] == "failed"
        assert len(calls["draft"]) == 3  # First draft plus a bounded two-request repair.
        assert run["result"]["response"]["kind"] == kind
        assert run["result"]["draft"]["answer"] == []
        assert run["result"]["usage"][-1]["error_code"] == "MODEL_SCHEMA_INVALID"
        assert run["result"]["usage"][-1]["requests"] == 2
        assert calls["draft"][1]["payload"]["required_response_kind"] == kind
        assert len(run["result"]["draft_history"]) == 1
        assert store.list_tasks("local") == []


def test_graph_repair_preserves_both_attempts_source_selection_and_previous_answer(tmp_path):
    text = "A: The accepted price is twelve Euros. " + "first context " * 17 + "\n"
    text += "B: The budget is twelve Euros fifty cents. " + "second context " * 17 + "\n"

    def draft(payload, attempt):
        index = 0 if attempt == 1 else 1
        return wire_answer(payload, text="The accepted price is twelve Euros." if attempt == 1 else "The budget is twelve Euros fifty cents.",
                           ids=[payload["evidence_units"][index]["unit_id"]])

    def review(_, attempt):
        return {"assessment": "incomplete" if attempt == 1 else "complete",
                "missing_aspects": ["budget"] if attempt == 1 else [], "rationale": "Fixture comparison."}

    with http_workflow(tmp_path, text, draft, query="price budget", aspects=["price", "budget"], review=review) as (_, meeting, workflow, calls):
        run = start(meeting, workflow, "Explain the price and budget.")
        assert run["status"] == "completed"
        history = run["result"]["draft_history"]
        assert len(history) == 2
        assert history[0]["citation_selection"] != history[1]["citation_selection"]
        assert history[1]["citation_selection"] == run["result"]["citation_selection"]
        assert calls["draft"][1]["payload"]["previous_response"] == history[0]["response"]
        assert calls["draft"][1]["payload"]["previous_draft"] == history[0]["draft"]
        assert history[0]["draft"]["answer"][0]["citations"][0]["quote"].startswith("A:")
        assert history[1]["draft"]["answer"][0]["citations"][0]["quote"].startswith("B:")
        assert [item["attempt"] for item in history] == [1, 2]
