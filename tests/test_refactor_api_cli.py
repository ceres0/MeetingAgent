"""M6 contract tests use supplied synthetic fixtures and real SQLite/services.

ApiScriptedModel is deliberately an offline ModelPort: only source text actually
present in each call can produce an action. No endpoints or Store methods are mocked.
"""

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.provider import FakeModel

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs/refactor_plan"
TOKENS = {"alpha": "alpha-refactor-secret-0123456789", "beta": "beta-refactor-secret-0123456789"}
HEADERS = {"X-API-Key": TOKENS["alpha"]}


def fixture(identifier):
    return next(item for item in json.loads((SPEC / "synthetic_meetings.json").read_text())["meetings"]
                if item["id"] == identifier)


def meeting_input(identifier):
    item = fixture(identifier)
    return {"title": item["title"], "transcript": item["source_text"],
            "meeting_date": item["meeting_datetime"][:10],
            "meeting_timezone": item["meeting_timezone"]}


class ApiScriptedModel(FakeModel):
    """FX05/FX08/FX09 source-driven responses for offline integration, not NLU."""

    def complete(self, stage, payload):
        usage = {"provider": "scripted-offline", "stage": stage, "requests": 1,
                 "input_tokens": 0, "output_tokens": 0, "schema_retries": 0,
                 "transport_retries": 0, "latency_ms": 0, "unknown_usage": False}
        if stage == "plan":
            return {"queries": [payload["question"][:300], "确认 提交 测试 报告 行动"],
                    "aspects": [], "rationale": "offline fixture routing"}, usage
        if stage in {"review", "review_batch", "coverage_check"}:
            return {"assessment": "complete", "missing_aspects": [],
                    **({"issues": []} if stage != "coverage_check" else {}),
                    "rationale": "scripted approval of supplied field provenance"}, usage
        if stage == "reconcile_actions":
            return {"actions": payload["candidates"], "uncertainties": [],
                    "insufficient_evidence": False}, usage
        units = payload.get("evidence_units") or build_evidence_units(payload.get("evidence", []), max_unit_chars=400)
        actions = []
        for unit in units:
            text = unit["quote"]
            matches = []
            if "确定由小王在下周五前提交测试报告" in text:
                matches.append(("提交测试报告", "小王", "下周五"))
            if "确认小安整理安全演练记录" in text:
                matches.append(("整理安全演练记录", "小安", None))
            matches.extend((match[2], match[1], None) for match in re.finditer(
                r"确认由(成员\d+)完成“([^”]+)”", text))
            for title, owner, due_date in matches:
                identifier = unit["unit_id"]
                citation = {key: unit[key] for key in (
                    "chunk_id", "quote", "meeting_id", "workspace_id", "source_revision",
                    "char_start", "char_end", "line_start", "line_end") if key in unit}
                citation["evidence_id"] = identifier
                actions.append({"title": title, "owner": owner, "due_date": due_date,
                                "citations": [citation], "semantic_status": "confirmed",
                                "field_support": {field: {"origin": "meeting_explicit", "support": "supported",
                                                            "supporting_evidence_ids": [identifier]}
                                                  for field in ("title", "owner", "due_date")
                                                  if field != "due_date" or due_date is not None}})
        if stage == "extract_window":
            return {"actions": actions, "uncertainties": [], "insufficient_evidence": False}, usage
        if stage == "draft":
            if payload.get("mode") == "actions":
                return {"answer": [], "actions": actions, "uncertainties": [],
                        "insufficient_evidence": False}, usage
            answer = []
            if units:
                unit = units[0]
                cite = {key: unit[key] for key in (
                    "chunk_id", "quote", "meeting_id", "workspace_id", "source_revision",
                    "char_start", "char_end", "line_start", "line_end") if key in unit}
                cite["evidence_id"] = unit["unit_id"]
                answer = [{"text": unit["quote"], "citations": [cite],
                           "field_support": {"text": {"origin": "meeting_explicit", "support": "supported",
                                                       "supporting_evidence_ids": [unit["unit_id"]]}}}]
            return {"answer": answer, "actions": [], "uncertainties": [],
                    "insufficient_evidence": not answer}, usage
        raise AssertionError(f"unhandled scripted stage: {stage}")


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path, api_tokens=TOKENS,
                        refactor_enabled=True, scan_window_chars=800, scan_overlap_chars=120)
    with TestClient(create_app(settings, ApiScriptedModel())) as client:
        yield client


def start_actions(client, identifier="FX05", headers=HEADERS):
    saved = client.post("/v1/meetings", json=meeting_input(identifier), headers=headers)
    assert saved.status_code == 201, saved.text
    response = client.post("/v1/runs", json={"meeting_id": saved.json()["meeting_id"],
                           "question": fixture(identifier)["queries"][0], "mode": "actions", "scope": "full"},
                           headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "awaiting_approval", response.json()
    return response.json()


def test_api_full_scan_edit_approval_and_repeat(client):
    """AT-046 L2 L3: supplied FX08, actual API→Workflow→SQLite versioned loop."""
    run = start_actions(client, "FX08")
    run_id = run["run_id"]
    base = f"/v1/runs/{run_id}"
    assert run["result"]["coverage"]["scan_complete"] is True
    assert client.get("/v1/tasks", headers=HEADERS).json() == []
    old = client.get(base + "/proposal", headers=HEADERS).json()
    assert len(old["actions"]) == 12
    action_id = old["actions"][0]["item_id"]
    edited = client.post(base + "/proposal/revisions", json={
        "base_revision": old["revision"], "base_hash": old["proposal_hash"],
        "patches": {action_id: {"owner": "合成人工负责人"}}, "reason": "offline API revision",
        "idempotency_key": "api-revision-1"}, headers=HEADERS)
    assert edited.status_code == 201, edited.text
    current = client.get(base + "/proposal", headers=HEADERS).json()
    assert current["revision"] == old["revision"] + 1
    changed = next(action for action in current["actions"] if action["item_id"] == action_id)
    assert changed["field_support"]["owner"]["origin"] == "human_override"
    assert changed["field_support"]["owner"]["supporting_evidence_ids"] == []
    history = client.get(base + "/proposal/history", headers=HEADERS).json()
    assert len(history) == 2
    old_approval = {"proposal_hash": old["proposal_hash"], "revision": old["revision"], "decision": "approve"}
    stale = client.post(base + "/approval", json=old_approval, headers=HEADERS)
    assert stale.status_code == 409 and stale.json()["code"]
    approval = old_approval | {"proposal_hash": current["proposal_hash"], "revision": current["revision"]}
    approved = client.post(base + "/approval", json=approval, headers=HEADERS)
    assert approved.status_code == 200 and approved.json()["status"] == "completed", approved.text
    assert client.post(base + "/approval", json=approval, headers=HEADERS).json()["status"] == "completed"
    tasks = client.get("/v1/tasks", headers=HEADERS).json()
    assert len(tasks) == 12 and all(task["task_id"] for task in tasks)
    with sqlite3.connect(client.app.state.store.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 12


def test_api_server_subject_and_workspace_authority(client):
    """AT-029 L3: client actor/workspace forgery and every scoped surface are denied."""
    run = start_actions(client)
    base = f"/v1/runs/{run['run_id']}"
    proposal = client.get(base + "/proposal", headers=HEADERS).json()
    approval = {"proposal_hash": proposal["proposal_hash"], "revision": proposal["revision"], "decision": "approve"}
    for injected in ({"approved_by": "administrator"}, {"workspace_id": "beta"}, {"actor_id": "admin"}):
        assert client.post(base + "/approval", json=approval | injected, headers=HEADERS).status_code == 422
    beta = {"X-API-Key": TOKENS["beta"], "X-Workspace-ID": "alpha"}
    for suffix in ("", "/proposal", "/proposal/history", "/events"):
        assert client.get(base + suffix, headers=beta).status_code == 404
    edit = {"base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
            "patches": {proposal["actions"][0]["item_id"]: {"owner": "bad actor"}}, "reason": "denied"}
    assert client.post(base + "/proposal/revisions", json=edit, headers=beta).status_code == 404
    assert client.post(base + "/approval", json=approval, headers=beta).status_code == 404
    assert client.post(base + "/retry", headers=beta).status_code == 404
    assert client.get("/v1/tasks", headers=beta).json() == []
    accepted = client.post(base + "/approval", json=approval, headers=HEADERS)
    assert accepted.json()["status"] == "completed", accepted.text
    current = client.get(base + "/proposal", headers=HEADERS).json()
    serialized = json.dumps(current, ensure_ascii=False)
    assert "api-key:alpha" in serialized
    assert "administrator" not in serialized


def test_api_human_distinct_confirmation_versions_and_executes_possible_duplicate(tmp_path):
    """AT-037 L2 L3: FX05 unresolved identity needs human provenance, a new hash and approval."""
    class ParaphrasedModel(ApiScriptedModel):
        paraphrase = False

        def complete(self, stage, payload):
            output, usage = super().complete(stage, payload)
            if self.paraphrase and stage == "extract_window":
                for action in output["actions"]:
                    action["title"] = "测试报告提交"
                    action["source_action_quote"] = None
            return output, usage

    model = ParaphrasedModel()
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path,
                        api_tokens=TOKENS, refactor_enabled=True)
    with TestClient(create_app(settings, model)) as client:
        first = start_actions(client)
        first_path = f"/v1/runs/{first['run_id']}"
        first_proposal = client.get(first_path + "/proposal", headers=HEADERS).json()
        response = client.post(first_path + "/approval", json={
            "proposal_hash": first_proposal["proposal_hash"], "revision": first_proposal["revision"],
            "decision": "approve"}, headers=HEADERS)
        assert response.json()["status"] == "completed", response.text
        original_task = client.get("/v1/tasks", headers=HEADERS).json()[0]

        model.paraphrase = True
        response = client.post("/v1/runs", json={
            "meeting_id": first["meeting_id"], "question": fixture("FX05")["queries"][0],
            "mode": "actions", "scope": "full"}, headers=HEADERS)
        assert response.json()["status"] == "awaiting_approval", response.text
        path = f"/v1/runs/{response.json()['run_id']}"
        pending = client.get(path + "/proposal", headers=HEADERS).json()
        item_id = pending["actions"][0]["item_id"]
        assert pending["source_relations"][item_id]["status"] == "possible_duplicate"
        assert len(client.get("/v1/tasks", headers=HEADERS).json()) == 1
        edit = {"base_revision": pending["revision"], "base_hash": pending["proposal_hash"],
                "patches": {item_id: {"duplicate_resolution": "confirmed_distinct"}},
                "reason": "人工核对：此条为另一次独立提交，明确创建不同任务", "idempotency_key": "distinct-confirmation"}
        for invalid in ("unresolved", "automatic", True, {"value": "confirmed_distinct"}):
            rejected = client.post(path + "/proposal/revisions", json=edit | {
                "patches": {item_id: {"duplicate_resolution": invalid}}}, headers=HEADERS)
            assert rejected.status_code == 422
        edited = client.post(path + "/proposal/revisions", json=edit, headers=HEADERS)
        assert edited.status_code == 201, edited.text
        current = client.get(path + "/proposal", headers=HEADERS).json()
        assert current["revision"] == pending["revision"] + 1
        assert current["proposal_hash"] != pending["proposal_hash"]
        support = current["actions"][0]["field_support"]["duplicate_resolution"]
        assert support["origin"] == "human_override" and support["supporting_evidence_ids"] == []
        assert support["human_change_event_id"]
        assert current["source_relations"][item_id]["identity_origin"] == "human_declared_distinct"
        assert len(client.get("/v1/tasks", headers=HEADERS).json()) == 1
        stale = client.post(path + "/approval", json={
            "proposal_hash": pending["proposal_hash"], "revision": pending["revision"],
            "decision": "approve"}, headers=HEADERS)
        assert stale.status_code == 409 and stale.json()["code"] == "proposal_revision_conflict"
        approval = {"proposal_hash": current["proposal_hash"], "revision": current["revision"], "decision": "approve"}
        for _ in range(2):
            approved = client.post(path + "/approval", json=approval, headers=HEADERS)
            assert approved.json()["status"] == "completed", approved.text
        tasks = client.get("/v1/tasks", headers=HEADERS).json()
        assert len(tasks) == 2
        assert next(task for task in tasks if task["task_id"] == original_task["task_id"]) == original_task
        created = next(task for task in tasks if task["task_id"] != original_task["task_id"])
        assert created["source_action_id"] is None and created["human_action_id"].startswith("ha_")
        assert created["identity_origin"] == "human_declared_distinct"
        assert created["identity_confirmation_event_id"] == support["human_change_event_id"]
        with sqlite3.connect(tmp_path / "business.db") as connection:
            row = connection.execute("SELECT actor_id,changes FROM human_change_events WHERE event_id=?",
                                     (support["human_change_event_id"],)).fetchone()
        assert row[0] == "api-key:alpha"
        assert json.loads(row[1])[0]["after"] == "confirmed_distinct"


def test_event_cursor_replay_uses_persisted_ids_without_side_effects(client):
    """AT-047 L3: cursor replay uses real durable event IDs and checks run authority."""
    run = start_actions(client)
    base = f"/v1/runs/{run['run_id']}"
    all_events = client.get(base + "/events", headers=HEADERS).text
    ids = [int(line[4:]) for line in all_events.splitlines() if line.startswith("id: ")]
    assert ids and ids == sorted(set(ids))
    pivot = ids[len(ids) // 2]
    tail = client.get(base + "/events", headers=HEADERS | {"Last-Event-ID": str(pivot)}).text
    tail_ids = [int(line[4:]) for line in tail.splitlines() if line.startswith("id: ")]
    assert tail_ids == [value for value in ids if value > pivot]
    assert client.get(base + "/events", headers=HEADERS | {"Last-Event-ID": str(ids[-1])}).text == ""
    assert client.get(base + "/events", headers={"X-API-Key": TOKENS["beta"]}).status_code == 404
    rows = client.app.state.store.list_events("alpha", run["run_id"])
    assert [row.get("id", row.get("event_id")) for row in rows] == ids
    assert client.get("/v1/tasks", headers=HEADERS).json() == []


def test_api_cancel_prevents_later_approval_and_retry(client):
    """AT-031 L3 (cancel branch): cancellation persists through retry and forbids execution."""
    run = start_actions(client)
    base = f"/v1/runs/{run['run_id']}"
    proposal = client.get(base + "/proposal", headers=HEADERS).json()
    cancel = {"base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
              "reason": "合成任务取消"}
    response = client.post(base + "/cancel", json=cancel, headers=HEADERS)
    assert response.status_code == 200, response.text
    approval = {"revision": proposal["revision"], "proposal_hash": proposal["proposal_hash"], "decision": "approve"}
    rejected = client.post(base + "/approval", json=approval, headers=HEADERS)
    assert rejected.status_code == 403 and rejected.json()["code"] == "run_terminal", rejected.text
    retried = client.post(base + "/retry", headers=HEADERS)
    assert retried.status_code == 200 and retried.json()["status"] == "cancelled", retried.text
    assert client.get("/v1/tasks", headers=HEADERS).json() == []


def test_edit_patch_validation_does_not_echo_sensitive_input(client):
    """L3: malformed patch values and non-whitelisted facts fail at the HTTP boundary."""
    run = start_actions(client)
    base = f"/v1/runs/{run['run_id']}"
    proposal = client.get(base + "/proposal", headers=HEADERS).json()
    secret = fixture("FX09")["test_secret_marker"]
    for patch in ({"owner": {"nested": secret}}, {"condition_status": {"nested": secret}},
                  {"title": {"nested": secret}}, {"condition": secret}, {"field_support": secret}):
        response = client.post(base + "/proposal/revisions", json={
            "base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
            "patches": {proposal["actions"][0]["item_id"]: patch}, "reason": "invalid test"}, headers=HEADERS)
        assert response.status_code == 422 and secret not in response.text
    for update, expected_code in (({"patches": {"unknown-item": {"owner": "小李"}}}, "invalid_proposal_patch"),
                                  ({"patches": {}, "selected_item_ids": ["unknown-item"]}, "invalid_selection")):
        response = client.post(base + "/proposal/revisions", json={
            "base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
            "reason": "invalid IDs", **update}, headers=HEADERS)
        assert response.status_code == 409 and response.json()["code"] == expected_code
    unchanged = client.get(base + "/proposal", headers=HEADERS).json()
    assert unchanged["proposal_hash"] == proposal["proposal_hash"] and unchanged["status"] == "awaiting_approval"


def test_synthetic_secrets_and_source_are_not_logged_or_echoed(tmp_path, caplog):
    """AT-049 L3: FX09, synthetic key, validation/provider errors, SSE and capture logs."""
    secret = fixture("FX09")["test_secret_marker"]

    class FailingModel(ApiScriptedModel):
        def complete(self, stage, payload):
            if stage in {"draft", "extract_window"}:
                raise RuntimeError(secret + fixture("FX09")["source_text"])
            return super().complete(stage, payload)

    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path,
                        api_tokens={"alpha": secret}, refactor_enabled=True)
    headers = {"X-API-Key": secret}
    with TestClient(create_app(settings, FailingModel())) as client:
        invalid = client.post("/v1/meetings", json=meeting_input("FX09") | {"meeting_date": secret}, headers=headers)
        assert invalid.status_code == 422 and secret not in invalid.text
        invalid_key = client.post("/v1/meetings", json=meeting_input("FX09") | {secret: "untrusted"}, headers=headers)
        assert invalid_key.status_code == 422 and secret not in invalid_key.text
        saved = client.post("/v1/meetings", json=meeting_input("FX09"), headers=headers).json()
        failed = client.post("/v1/runs", json={"meeting_id": saved["meeting_id"], "question": "整理全部行动项",
                                              "mode": "actions", "scope": "full"}, headers=headers)
        assert failed.status_code == 200 and failed.json()["status"] in {"failed", "needs_review"}
        events = client.get(f"/v1/runs/{failed.json()['run_id']}/events", headers=headers).text
        for output in (invalid.text, failed.text, events, caplog.text):
            assert secret not in output
        assert fixture("FX09")["source_text"] not in events + caplog.text
        assert client.get("/v1/tasks", headers=headers).json() == []
    for database in ("business.db", "checkpoints.db"):
        with sqlite3.connect(tmp_path / database) as connection:
            stored = "\n".join(connection.iterdump())
        assert secret not in stored and secret.encode().hex() not in stored.lower()


def subprocess_env(tmp_path):
    environment = os.environ.copy()
    for key in list(environment):
        if key.startswith(("AGENT_", "DEEPSEEK_", "MIMO_", "JEV_", "CODEX_", "OPENAI_")):
            environment.pop(key)
    environment.update({"PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT / "tests"))),
                        "HARNESS_PROVIDER": "fake", "AGENT_DATA_DIR": str(tmp_path / "runtime"),
                        "AGENT_REFACTOR_ENABLED": "true", "AGENT_SCAN_WINDOW_CHARS": "800",
                        "AGENT_SCAN_OVERLAP_CHARS": "120", "AGENT_API_TOKENS": json.dumps(TOKENS)})
    return environment


def cli_call(tmp_path, *args, expected=0, forbidden=()):
    code = ("import meeting_agent.cli as cli; "
            "from test_refactor_api_cli import ApiScriptedModel; "
            "cli.FakeModel = ApiScriptedModel; cli.app()")
    result = subprocess.run([sys.executable, "-c", code, *args], cwd=tmp_path,
                            env=subprocess_env(tmp_path), capture_output=True, text=True, timeout=45)
    assert result.returncode == expected, result.stdout + result.stderr
    for marker in forbidden:
        assert marker not in result.stdout + result.stderr
    return json.loads(result.stdout)


def test_real_cli_subprocess_import_qa_full_edit_approve_repeat(tmp_path):
    """AT-046 L2 L3: FX05, separate real CLI process for each command, same SQLite files."""
    source_file = tmp_path / "meeting.json"
    source_file.write_text(json.dumps(meeting_input("FX05"), ensure_ascii=False))
    saved = cli_call(tmp_path, "ingest", str(source_file))
    qa = cli_call(tmp_path, "run", saved["meeting_id"], "谁提交测试报告", "--fake")
    assert qa["status"] == "completed", qa
    assert cli_call(tmp_path, "tasks") == []
    run = cli_call(tmp_path, "run", saved["meeting_id"], "整理全部行动", "--actions", "--scope", "full", "--fake")
    assert run["status"] == "awaiting_approval", run
    proposal = cli_call(tmp_path, "proposal", run["run_id"])
    edit_file = tmp_path / "revision.json"
    edit_file.write_text(json.dumps({"base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
                                    "patches": {proposal["actions"][0]["item_id"]: {"owner": "小李"}},
                                    "reason": fixture("FX05")["human_revision_example"]["reason"],
                                    "idempotency_key": "cli-edit-1"}, ensure_ascii=False))
    cli_call(tmp_path, "edit-proposal", run["run_id"], str(edit_file))
    current = cli_call(tmp_path, "proposal", run["run_id"])
    assert len(cli_call(tmp_path, "proposal", run["run_id"], "--history")) == 2
    for _ in range(2):
        approved = cli_call(tmp_path, "approve", run["run_id"], current["proposal_hash"],
                            "--revision", str(current["revision"]))
        assert approved["status"] == "completed", approved
    tasks = cli_call(tmp_path, "tasks")
    assert len(tasks) == 1 and tasks[0]["owner"] == "小李" and tasks[0]["task_id"]
    assert cli_call(tmp_path, "show", run["run_id"])["result"]["coverage"]["scan_complete"]


def test_cli_invalid_meeting_redacts_original_input(tmp_path):
    """AT-049 L3: real CLI validation failure does not print source or synthetic secrets."""
    secret = fixture("FX09")["test_secret_marker"]
    invalid_file = tmp_path / "invalid-meeting.json"
    invalid_file.write_text(json.dumps(meeting_input("FX09") | {"meeting_date": secret}))
    result = cli_call(tmp_path, "ingest", str(invalid_file), expected=2,
                      forbidden=(secret, fixture("FX09")["source_text"]))
    assert result == {"error": "INVALID_REQUEST"}


def test_real_api_process_http_smoke(tmp_path):
    """AT-046 L2 L3: independent uvicorn process and real loopback HTTP + SQLite."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    code = ("import uvicorn; from meeting_agent.api import create_app; "
            "from meeting_agent.config import Settings; "
            "from test_refactor_api_cli import ApiScriptedModel; "
            f"uvicorn.run(create_app(Settings(), ApiScriptedModel()), host='127.0.0.1', port={port}, "
            "log_level='warning', proxy_headers=False)")
    process = subprocess.Popen([sys.executable, "-c", code], cwd=tmp_path, env=subprocess_env(tmp_path),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False) as client:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.ConnectError:
                    if process.poll() is not None:
                        stdout, stderr = process.communicate()
                        pytest.fail(stdout + stderr)
                    time.sleep(0.05)
            else:
                pytest.fail("API process did not become ready")
            run = start_actions(client)
            path = f"/v1/runs/{run['run_id']}"
            proposal = client.get(path + "/proposal", headers=HEADERS).json()
            edited = client.post(path + "/proposal/revisions", json={
                "base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
                "patches": {proposal["actions"][0]["item_id"]: {"owner": "小李"}},
                "reason": "HTTP process edit", "idempotency_key": "process-edit"}, headers=HEADERS)
            assert edited.status_code == 201, edited.text
            current = client.get(path + "/proposal", headers=HEADERS).json()
            approval = {"revision": current["revision"], "proposal_hash": current["proposal_hash"], "decision": "approve"}
            for _ in range(2):
                approved = client.post(path + "/approval", json=approval, headers=HEADERS)
                assert approved.json()["status"] == "completed", approved.text
            assert len(client.get("/v1/tasks", headers=HEADERS).json()) == 1
        with sqlite3.connect(tmp_path / "runtime/business.db") as conn:
            assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
    finally:
        process.terminate()
        process.communicate(timeout=10)


def test_refactor_settings_preserve_baseline_and_validate_bounds():
    """L1: new feature defaults off; existing retrieval baseline is unchanged."""
    defaults = Settings(_env_file=None)
    assert defaults.refactor_enabled is False
    assert (defaults.retrieval_mode, defaults.chunking_engine, defaults.chunking_backend,
            defaults.max_context_chars, defaults.jev_mode) == ("bm25", "v2", "lexical", 6000, "off")
    assert {name: defaults.workflow_options[name] for name in (
        "max_input_chars", "max_output_chars", "max_processing_seconds", "max_output_chars_per_call",
    )} == {"max_input_chars": 8_000_000, "max_output_chars": 32_768_000,
           "max_processing_seconds": 36_000, "max_output_chars_per_call": 64_000}
    for invalid in ({"scan_window_chars": 31}, {"max_model_calls": 0},
                    {"scan_window_chars": 100, "scan_overlap_chars": 100}, {"max_scan_candidates": 257},
                    {"max_input_chars": 0}, {"max_output_chars": 0}, {"max_processing_seconds": 0},
                    {"max_processing_seconds": 86_401}, {"max_input_chars": 1_000_000_001},
                    {"max_output_chars_per_call": 255}, {"max_output_chars_per_call": 2_000_001}):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **invalid)
