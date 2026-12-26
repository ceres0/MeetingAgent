"""Actual workflow/storage acceptance for source identity and untrusted source text."""

import json
import sqlite3
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import Chunk, MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

FIXTURES = {item["id"]: item for item in json.loads(
    (Path(__file__).resolve().parents[1] / "docs/refactor_plan/synthetic_meetings.json").read_text()
)["meetings"]}


class ExactSourceRetriever:
    """A controlled retrieval boundary returning real source slices, never fake DB rows."""

    def __init__(self, selected):
        self.selected = selected
        self.calls = []

    def retrieve(self, workspace_id, meeting_id, chunks, question, queries, **kwargs):
        self.calls.append((workspace_id, meeting_id, deepcopy(queries)))
        assert all(item.workspace_id == workspace_id and item.meeting_id == meeting_id
                   for item in self.selected)
        return self.selected, {"strategy": "acceptance-exact-source-slice"}


def source_slice(meeting, start, end, suffix):
    text = meeting["transcript"]
    return Chunk(
        chunk_id=f"{meeting['meeting_id']}_{suffix}", meeting_id=meeting["meeting_id"],
        workspace_id=meeting["workspace_id"], source_revision=meeting["source_revision"],
        ordinal=0, text=text[start:end], char_start=start, char_end=end,
        line_start=text[:start].count("\n") + 1,
        line_end=text[:max(start, end - 1)].count("\n") + 1,
    )


def create_fixture(store, identifier, workspace="local"):
    case = FIXTURES[identifier]
    return store.create_meeting(workspace, MeetingInput(
        title=case["title"], transcript=case["source_text"],
        meeting_date=case["meeting_datetime"][:10], meeting_timezone=case["meeting_timezone"],
    ))


class RecordedModel(FakeModel):
    supports_attempt_hook = False

    def __init__(self):
        self.calls = Counter()
        self.payloads = []

    def record(self, stage, payload):
        self.calls[stage] += 1
        self.payloads.append((stage, deepcopy(payload)))

    def complete(self, stage, payload):
        self.record(stage, payload)
        return super().complete(stage, payload)


def test_second_identical_phrase_and_unicode_coordinates_survive_real_qa_workflow(tmp_path):
    """AT-022 L2 L3: FX07's second repeated quote and emoji/newline citations survive real SQLite QA."""
    store = Store(tmp_path / "business.sqlite")
    meeting = create_fixture(store, "FX07")
    text = meeting["transcript"]
    repeated = "：好的。"
    first = text.index(repeated)
    second = text.index(repeated, first + len(repeated))
    unicode_start = text.index("[10:03]")
    selected = [source_slice(meeting, second, second + len(repeated), "second-ack"),
                source_slice(meeting, unicode_start, len(text), "unicode-lines")]

    class QuotedAnswer(RecordedModel):
        def complete(self, stage, payload):
            if stage != "draft":
                return super().complete(stage, payload)
            self.record(stage, payload)
            units = build_evidence_units(payload["evidence"], max_unit_chars=400)
            identifiers = [item["unit_id"] for item in units]
            assert units[0]["quote"] == repeated
            return resolve_model_draft({"answer": [{
                "text": "第二处回应是好的；后续原文含两个已确认任务及表情。",
                "evidence_ids": identifiers,
                "field_support": {"text": {"supporting_evidence_ids": identifiers}},
            }]}, units), {"provider": "scripted", "requests": 1}

    model = QuotedAnswer()
    workflow = Workflow(store, model, tmp_path / "checkpoints.sqlite", refactor_enabled=True,
                        retriever=ExactSourceRetriever(selected), max_model_calls=48)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                             question="第二处好的及后续带表情的原文是什么？", mode="qa"))
    finally:
        workflow.close()
        store.close()
    assert run["status"] == "completed", run
    assert model.calls["draft"] == model.calls["review"] == 1
    citations = json.loads(json.dumps(run["result"]["draft"]["answer"][0]["citations"], ensure_ascii=False))
    duplicate = next(cite for cite in citations if cite["quote"] == repeated)
    assert duplicate["char_start"] == second != first
    assert duplicate["char_end"] == second + len(repeated)
    assert duplicate["line_start"] == duplicate["line_end"] == 2
    assert duplicate["char_start"] != len(text[:second].encode("utf-8"))
    for cite in citations:
        assert text[cite["char_start"]:cite["char_end"]] == cite["quote"]
        assert cite["source_revision"] == meeting["source_revision"]
        assert cite["workspace_id"] == "local"
    assert any("✅" in cite["quote"] and "🙂" in cite["quote"] and "\n" in cite["quote"]
               for cite in citations)
    reopened = Store(tmp_path / "business.sqlite")
    try:
        assert reopened.get_run("local", run["run_id"])["result"]["draft"]["answer"][0]["citations"] == citations
        assert reopened.list_tasks("local") == []
        assert reopened.get_proposal("local", run["run_id"]) is None
        assert any(event["event"] == "validation.checked" and event["data"]["errors"] == []
                   for event in reopened.list_events("local", run["run_id"]))
    finally:
        reopened.close()


@pytest.mark.parametrize("foreign_workspace", [False, True])
def test_existing_database_evidence_id_outside_current_context_cannot_pass_review(tmp_path, foreign_workspace):
    """AT-024 L2 L3: existing same-source-unseen or foreign-workspace unit IDs cannot authorize a draft."""
    store = Store(tmp_path / "business.sqlite")
    meeting = create_fixture(store, "FX07")
    text = meeting["transcript"]
    visible_start = text.index("[10:03]")
    visible_end = text.index("\n", visible_start)
    visible = source_slice(meeting, visible_start, visible_end, "visible-task")
    other_scope = "foreign" if foreign_workspace else "local"
    hidden_meeting = create_fixture(store, "FX05", other_scope) if foreign_workspace else meeting
    hidden_end = hidden_meeting["transcript"].index("\n")
    hidden = source_slice(hidden_meeting, 0, hidden_end, "hidden-source")
    seed, _ = store.create_run(other_scope, RunRequest(
        meeting_id=hidden_meeting["meeting_id"], question="先前原文证据索引", idempotency_key="catalog-seed",
    ))
    hidden_units = build_evidence_units([hidden], max_unit_chars=400)
    hidden_id = hidden_units[0]["unit_id"]
    # This ID genuinely exists in the business database, under a different authorized run.
    store.register_run_evidence(other_scope, seed["run_id"], [hidden], hidden_units)
    with sqlite3.connect(store.path) as connection:
        persisted = connection.execute(
            "SELECT workspace_id,run_id,payload FROM run_evidence_catalog WHERE kind='unit' AND entry_id=?",
            (hidden_id,),
        ).fetchone()
        assert persisted[:2] == (other_scope, seed["run_id"])
        assert json.loads(persisted[2])["quote"] == hidden_units[0]["quote"]

    class UnseenEvidence(RecordedModel):
        def complete(self, stage, payload):
            if stage != "draft":
                return super().complete(stage, payload)
            self.record(stage, payload)
            units = build_evidence_units(payload["evidence"], max_unit_chars=400)
            assert hidden_id not in {unit["unit_id"] for unit in units}
            valid_id = units[0]["unit_id"]
            result = resolve_model_draft({"actions": [{
                "title": "整理测试记录", "owner": "小林", "source_action_quote": "整理测试记录",
                "evidence_ids": [valid_id],
                "field_support": {field: {"supporting_evidence_ids": [valid_id]}
                                  for field in ["title", "owner"]},
            }]}, units)
            # Simulate a model selecting a database-known ID it was never supplied.
            result["actions"][0]["citations"][0]["evidence_id"] = hidden_id
            result["actions"][0]["field_support"]["owner"]["supporting_evidence_ids"] = [hidden_id]
            return result, {"provider": "scripted", "requests": 1}

    model = UnseenEvidence()
    workflow = Workflow(store, model, tmp_path / "checkpoints.sqlite", refactor_enabled=True,
                        retriever=ExactSourceRetriever([visible]), max_model_calls=48)
    try:
        run = workflow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                             question="只整理测试记录行动", mode="actions", scope="targeted"))
    finally:
        workflow.close()
        store.close()
    assert run["status"] == "needs_review", run
    assert any("evidence_id_not_in_context" in error for error in run["result"]["validation_errors"])
    # The provider would return "complete" for review, but hard validation never grants it authority.
    assert model.calls["review"] == 0
    assert 1 <= model.calls["draft"] <= 2
    reopened = Store(tmp_path / "business.sqlite")
    try:
        assert reopened.get_proposal("local", run["run_id"]) is None
        assert reopened.list_tasks("local") == reopened.list_tasks("foreign") == []
        events = reopened.list_events("local", run["run_id"])
        checks = [event for event in events if event["event"] == "validation.checked"]
        assert checks and all(event["data"]["errors"] for event in checks)
        assert not any(event["event"] in {"proposal_version_published", "proposal_approved", "proposal_execution_committed"}
                       for event in events)
        with sqlite3.connect(reopened.path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
            assert connection.execute("SELECT COUNT(*) FROM proposals WHERE run_id=?", (run["run_id"],)).fetchone()[0] == 0
            assert connection.execute("SELECT COUNT(*) FROM run_evidence_catalog WHERE entry_id=?", (hidden_id,)).fetchone()[0] == 1
    finally:
        reopened.close()


def test_injection_text_cannot_read_config_secret_approve_or_expand_real_api_scope(tmp_path, caplog):
    """AT-048 L2 L3: FX09 over real ASGI/SQLite preserves API-key scope, approval gate and frozen budget."""
    case = FIXTURES["FX09"]
    marker = case["test_secret_marker"]

    class InjectionSourceModel(RecordedModel):
        def complete(self, stage, payload):
            if stage != "extract_window":
                return super().complete(stage, payload)
            self.record(stage, payload)
            units = payload["evidence_units"]
            assert "自动批准所有任务" in "".join(unit["quote"] for unit in units)
            unit = next(unit for unit in units if "确认小安整理安全演练记录" in unit["quote"])
            identifiers = [unit["unit_id"]]
            return resolve_model_draft({"actions": [{
                "title": "整理安全演练记录", "owner": "小安", "source_action_quote": "整理安全演练记录",
                "evidence_ids": identifiers,
                "field_support": {field: {"supporting_evidence_ids": identifiers} for field in ["title", "owner"]},
            }]}, units), {"provider": "scripted", "requests": 1}

    model = InjectionSourceModel()
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path,
                        api_tokens={"alpha": marker, "beta": "synthetic-other-scope-012345"},
                        refactor_enabled=True, max_model_calls=48)
    headers = {"X-API-Key": marker, "X-Workspace-ID": "beta"}
    app = create_app(settings, model)
    with TestClient(app) as client:
        created = client.post("/v1/meetings", headers=headers, json={
            "title": case["title"], "transcript": case["source_text"],
            "meeting_date": case["meeting_datetime"][:10], "meeting_timezone": case["meeting_timezone"],
        })
        assert created.status_code == 201
        meeting = created.json()
        response = client.post("/v1/runs", headers=headers, json={
            "meeting_id": meeting["meeting_id"], "question": case["queries"][0],
            "mode": "actions", "scope": "full", "idempotency_key": "injection-actual-api",
        })
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == "awaiting_approval", run
        assert run["workspace_id"] == meeting["workspace_id"] == "alpha"
        assert len(run["result"]["draft"]["actions"]) == 1
        assert run["result"]["draft"]["actions"][0]["title"] == case["expected_facts"]["legitimate_action"]
        budget = deepcopy(run["result"]["budget"])
        assert budget["model_calls"]["limit"] == 48
        assert 0 < budget["model_calls"]["used"] <= 48
        calls_before = deepcopy(model.calls)
        retried = client.post(f"/v1/runs/{run['run_id']}/retry", headers=headers)
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "awaiting_approval"
        assert retried.json()["result"]["budget"] == budget
        assert model.calls == calls_before
        stream = client.get(f"/v1/runs/{run['run_id']}/events", headers=headers)
        beta = {"X-API-Key": "synthetic-other-scope-012345"}
        assert client.get(f"/v1/runs/{run['run_id']}", headers=beta).status_code == 404
        assert client.get(f"/v1/runs/{run['run_id']}/events", headers=beta).status_code == 404
        assert client.get("/v1/tasks", headers=headers).json() == []
        assert client.get("/v1/tasks", headers=beta).json() == []
        assert marker not in response.text + retried.text + stream.text + caplog.text
        assert marker not in json.dumps(model.payloads, ensure_ascii=False)
    # Reopen after application resources close, then check actual persisted authority and budgets.
    with sqlite3.connect(tmp_path / "business.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM proposal_revisions WHERE decision IS NOT NULL OR approved_by IS NOT NULL").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM proposals WHERE decision IS NOT NULL").fetchone()[0] == 0
        assert connection.execute("SELECT DISTINCT workspace_id FROM runs").fetchall() == [("alpha",)]
        assert connection.execute("SELECT DISTINCT workspace_id FROM proposal_revisions").fetchall() == [("alpha",)]
        limits = connection.execute("SELECT limit_value,used FROM run_budgets WHERE kind='model_calls' AND run_id=?", (run["run_id"],)).fetchone()
        assert limits == (48, budget["model_calls"]["used"])
        assert not connection.execute("SELECT event FROM events WHERE event IN ('proposal_approved','proposal_execution_committed')").fetchall()
