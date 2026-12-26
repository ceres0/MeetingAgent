"""Real workbench HTTP/SQLite/worker flows; all model and Feishu I/O is offline."""

import json
import time
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.feishu_delivery import FeishuConfig, FeishuDeliveryService
from meeting_agent.provider import FakeModel

TOKENS = {"alpha": "alpha-product-api-0123456789", "beta": "beta-product-api-0123456789"}
AUTH = {"X-API-Key": TOKENS["alpha"]}
OTHER = {"X-API-Key": TOKENS["beta"], "X-Workspace-ID": "alpha"}
PREFIX = "/v1/product"
TASKLIST = "ae4f0d2a-3154-446d-8b53-1a5d71b10766"
REMOTE_GUID = "14a5bd28-6da5-41e7-af87-0c18cde80552"
MEETING = {
    "title": "产品会议", "meeting_date": "2026-10-08", "meeting_timezone": "Asia/Shanghai",
    "transcript": "[10:00] 主持人：行动：整理测试记录；负责人：李明；截止：2026-10-10。\n"
                  "[10:01] 主持人：仅原文可见的保密备注 PRIVATE_TRANSCRIPT_SENTINEL。",
}


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    # Do not load the developer's .env or Feishu credentials, even during startup.
    monkeypatch.chdir(tmp_path)
    calls, transport = [], {"handler": None}

    def handle(request):
        calls.append(request)
        if transport["handler"] is None:
            pytest.fail("unexpected external delivery attempt")
        return transport["handler"](request)

    with httpx.Client(transport=httpx.MockTransport(handle)) as offline_http:
        monkeypatch.setattr("meeting_agent.api.FeishuDeliveryService", lambda store: FeishuDeliveryService(
            store, FeishuConfig.from_env({}), client=offline_http,
        ))
        settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path / "db",
                            api_tokens=TOKENS, retrieval_mode="bm25", jev_mode="off")

        @contextmanager
        def open_app(model=None):
            app = create_app(settings, model or FakeModel())
            with TestClient(app) as client:
                yield SimpleNamespace(client=client, app=app, calls=calls, transport=transport)

        yield open_app


@pytest.fixture
def rig(app_factory):
    with app_factory() as current:
        yield current


def request(rig, method, path, *, status=200, headers=None, **kwargs):
    response = rig.client.request(method, path, headers=AUTH if headers is None else headers, **kwargs)
    assert response.status_code == status, (method, path, response.status_code, response.text)
    return response.json()


def project(rig, name="发布项目"):
    return request(rig, "POST", f"{PREFIX}/projects", status=201, json={"name": name})


def member(rig, project_id, name="李明"):
    return request(rig, "POST", f"{PREFIX}/projects/{project_id}/members", status=201, json={
        "name": name, "email": "private-member@example.test", "feishu_open_id": "ou_testowner",
    })


def meeting(rig, project_id, *, key="import-one", **changes):
    return request(rig, "POST", f"{PREFIX}/meetings", status=201,
                   json={**MEETING, **changes, "project_id": project_id, "idempotency_key": key})


def wait_job(rig, job_id, *, expected="completed"):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = request(rig, "GET", f"{PREFIX}/jobs/{job_id}")
        if result["status"] not in {"queued", "running"}:
            assert result["status"] == expected, result
            return result
        time.sleep(0.01)
    pytest.fail(f"local fake worker did not finish job {job_id}")


def analyze(rig, meeting_id, *, key="analysis-one", expected="completed"):
    started = request(rig, "POST", f"{PREFIX}/meetings/{meeting_id}/analyze", status=202,
                      json={"idempotency_key": key})
    return wait_job(rig, started["job_id"], expected=expected)


def approved_task(rig):
    work = project(rig)
    person = member(rig, work["project_id"])
    source = meeting(rig, work["project_id"])
    job = analyze(rig, source["meeting_id"])
    proposal = request(rig, "GET", f"/v1/runs/{job['run_id']}/proposal")
    approval = {"proposal_hash": proposal["proposal_hash"], "revision": proposal["revision"],
                "decision": "approve"}
    request(rig, "POST", f"/v1/runs/{job['run_id']}/approval", json=approval)
    tasks = request(rig, "GET", f"{PREFIX}/tasks", params={"meeting_id": source["meeting_id"]})
    assert len(tasks) == 1
    return work, person, source, job, tasks[0]


def test_workbench_html_docs_and_server_selected_workspace(rig):
    for path in ("/", "/docs", "/share/unknown"):
        response = rig.client.get(path)
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert response.headers["referrer-policy"] == "no-referrer"
    assert rig.client.get(f"{PREFIX}/config").status_code == 401
    config = request(rig, "GET", f"{PREFIX}/config")
    assert config["workspace_id"] == "alpha" and config["fake"]
    assert not config["feishu"]["configured"]
    work = project(rig)
    pid = work["project_id"]
    assert request(rig, "GET", f"{PREFIX}/projects", headers=OTHER) == []
    for method, path, body in (
        ("GET", f"{PREFIX}/projects/{pid}", None),
        ("GET", f"{PREFIX}/projects/{pid}/agenda", None),
        ("POST", f"{PREFIX}/projects/{pid}/members", {"name": "越权成员"}),
        ("POST", f"{PREFIX}/projects/{pid}/share-links", {}),
    ):
        request(rig, method, path, headers=OTHER, json=body, status=404)
    assert request(rig, "GET", f"{PREFIX}/projects/{pid}")["members"] == []
    assert rig.calls == []


def test_analysis_edit_exact_revision_and_repeated_approval_create_one_task(rig):
    work = project(rig)
    member(rig, work["project_id"], "王芳")
    source = meeting(rig, work["project_id"])
    assert meeting(rig, work["project_id"])["meeting_id"] == source["meeting_id"]
    job = analyze(rig, source["meeting_id"])
    assert job["summary_run"]["status"] == "completed"
    assert job["run"]["status"] == "awaiting_approval"
    overview = request(rig, "GET", f"{PREFIX}/meetings/{source['meeting_id']}/overview")
    original = overview["proposal"]
    assert overview["summary"]["run_id"] == job["summary_run_id"]
    assert len(original["actions"]) == 1
    assert request(rig, "GET", f"{PREFIX}/tasks") == []
    repeated = analyze(rig, source["meeting_id"])
    assert (repeated["job_id"], repeated["run_id"], repeated["summary_run_id"]) == (
        job["job_id"], job["run_id"], job["summary_run_id"],
    )
    item_id = original["actions"][0]["item_id"]
    edited = request(rig, "POST", f"/v1/runs/{job['run_id']}/proposal/revisions", status=201, json={
        "base_revision": original["revision"], "base_hash": original["proposal_hash"],
        "patches": {item_id: {"title": "整理并核对测试记录", "owner": "王芳"}},
        "reason": "会后确认工作范围及排班", "idempotency_key": "proposal-edit",
    })
    current = request(rig, "GET", f"/v1/runs/{job['run_id']}/proposal")
    assert current["revision"] == 2 and edited
    assert current["proposal_hash"] != original["proposal_hash"]
    approval_path = f"/v1/runs/{job['run_id']}/approval"
    request(rig, "POST", approval_path, status=409, json={
        "proposal_hash": original["proposal_hash"], "revision": 1, "decision": "approve",
    })
    approval = {"proposal_hash": current["proposal_hash"], "revision": 2, "decision": "approve"}
    first = request(rig, "POST", approval_path, json=approval)
    second = request(rig, "POST", approval_path, json=approval)
    assert first["status"] == second["status"] == "completed"
    tasks = request(rig, "GET", f"{PREFIX}/tasks")
    assert len(tasks) == 1
    assert (tasks[0]["title"], tasks[0]["owner"]) == ("整理并核对测试记录", "王芳")
    assert tasks[0]["field_support"]["owner"]["origin"] == "human_override"
    assert len(request(rig, "GET", f"/v1/runs/{job['run_id']}/proposal/history")) == 2
    request(rig, "GET", f"{PREFIX}/jobs/{job['job_id']}", headers=OTHER, status=404)
    request(rig, "GET", f"{PREFIX}/meetings/{source['meeting_id']}/overview", headers=OTHER, status=404)
    request(rig, "POST", approval_path, headers=OTHER, json=approval, status=404)


def test_task_updates_are_versioned_replay_safe_and_keep_approved_snapshot(rig):
    _, _, _, _, task = approved_task(rig)
    path = f"{PREFIX}/tasks/{task['task_id']}"
    payload = {"base_version": 1, "patch": {"status": "in_progress"},
               "reason": "负责人已开始处理", "idempotency_key": "progress-one"}
    changed = request(rig, "PATCH", path, json=payload)
    assert changed["version"] == 2 and changed["status"] == "in_progress"
    assert changed["approved"]["status"] == "open"
    assert len(changed["history"]) == 1
    assert request(rig, "PATCH", path, json=payload) == changed
    request(rig, "PATCH", path, status=409, json={**payload, "patch": {"status": "completed"}})
    request(rig, "PATCH", path, status=409, json={**payload, "idempotency_key": "stale-progress"})
    request(rig, "PATCH", path, headers=OTHER, status=404, json=payload)
    request(rig, "GET", path, headers=OTHER, status=404)
    finished = request(rig, "PATCH", path, json={
        "base_version": 2, "patch": {"status": "completed"}, "reason": "已人工验收",
        "idempotency_key": "progress-two",
    })
    assert finished["version"] == 3 and len(finished["history"]) == 2
    assert finished["approved"] == task["approved"]


def test_second_meeting_agenda_keeps_open_task_and_explicit_decision_history(rig):
    work, _, first, _, task = approved_task(rig)
    pid = work["project_id"]
    old = request(rig, "POST", f"{PREFIX}/projects/{pid}/decisions", status=201, json={
        "meeting_id": first["meeting_id"], "title": "周五发布", "detail": "第一场人工记录",
    })
    second = meeting(rig, pid, key="second-meeting", title="下次例会",
                     transcript="主持人：发布改为下周二，原周五安排取消。")
    newer = request(rig, "POST", f"{PREFIX}/projects/{pid}/decisions", status=201, json={
        "meeting_id": second["meeting_id"], "title": "下周二发布", "detail": "第二场人工确认变更",
        "supersedes_id": old["decision_id"],
    })
    agenda = request(rig, "GET", f"{PREFIX}/projects/{pid}/agenda")
    assert [item["task_id"] for item in agenda["unfinished_tasks"]] == [task["task_id"]]
    assert {item["meeting_id"] for item in agenda["recent_meetings"]} == {first["meeting_id"], second["meeting_id"]}
    statuses = {item["decision_id"]: item["status"] for item in agenda["decisions"]}
    assert statuses == {old["decision_id"]: "superseded", newer["decision_id"]: "active"}
    assert len(agenda["decision_changes"]) == 2
    request(rig, "POST", f"{PREFIX}/projects/{pid}/decisions", status=409, json={
        "meeting_id": second["meeting_id"], "title": "重复覆盖旧决定", "supersedes_id": old["decision_id"],
    })


def test_share_is_read_only_redacted_revocable_and_expiring(rig):
    work, _, source, _, task = approved_task(rig)
    pid = work["project_id"]
    share_path = f"{PREFIX}/projects/{pid}/share-links"
    link = request(rig, "POST", share_path, status=201, json={})
    token = urlsplit(link["url"]).path.rsplit("/", 1)[-1]
    shared = rig.client.get(f"/v1/shared/{token}")
    assert shared.status_code == 200 and shared.json()["read_only"]
    assert shared.headers["cache-control"] == "no-store"
    assert shared.json()["tasks"][0]["task_id"] == task["task_id"]
    for forbidden in ("PRIVATE_TRANSCRIPT_SENTINEL", "private-member@example.test", "ou_testowner",
                      "transcript", "token_hash", "api_key", "feishu_open_id", *TOKENS.values()):
        assert forbidden not in shared.text
    assert shared.json()["tasks"][0]["citations"]
    assert rig.client.post(f"/v1/shared/{token}", json={}).status_code == 405
    update = {"base_version": 1, "patch": {"status": "completed"}, "reason": "未授权修改"}
    for headers in ({}, {"X-API-Key": token}):
        assert rig.client.patch(f"{PREFIX}/tasks/{task['task_id']}", headers=headers,
                                json=update).status_code == 401
    assert rig.client.get(f"{PREFIX}/meetings/{source['meeting_id']}/overview").status_code == 401
    listing = request(rig, "GET", share_path)
    assert token not in json.dumps(listing) and "token_hash" not in json.dumps(listing)
    request(rig, "DELETE", share_path + "/" + link["share_id"], headers=OTHER, status=404)
    request(rig, "DELETE", share_path + "/" + link["share_id"])
    assert rig.client.get(f"/v1/shared/{token}").status_code == 404
    expiring = request(rig, "POST", share_path, status=201, json={"expires_in_days": 1})
    expired_token = urlsplit(expiring["url"]).path.rsplit("/", 1)[-1]
    with rig.app.state.store._connection(write=True) as db:
        db.execute("UPDATE project_share_links SET expires_at=? WHERE share_id=?",
                   ("2000-01-01T00:00:00+00:00", expiring["share_id"]))
    assert rig.client.get(f"/v1/shared/{expired_token}").status_code == 404


def test_feishu_missing_configuration_then_explicit_mock_delivery_is_idempotent(rig):
    _, _, _, _, task = approved_task(rig)
    base = f"{PREFIX}/tasks/{task['task_id']}/delivery"
    absent = request(rig, "POST", base + "/preview", status=409)
    assert absent["code"] == "feishu_not_configured" and rig.calls == []
    rig.app.state.feishu.config = FeishuConfig.from_env({
        "FEISHU_APP_ID": "cli_offline_test", "FEISHU_APP_SECRET": "private-feishu-secret",
        "FEISHU_TASKLIST_GUID": TASKLIST, "MEETING_AGENT_PUBLIC_BASE_URL": "https://local.example.test",
    })

    def handle(outbound):
        assert outbound.url.host == "open.feishu.cn"
        if outbound.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "private-access-token", "expire": 7200})
        assert outbound.method == "POST" and outbound.url.path.endswith("/task/v2/tasks")
        assert outbound.headers["authorization"] == "Bearer private-access-token"
        body = json.loads(outbound.content)
        assert body["members"] == [{"id": "ou_testowner", "type": "user", "role": "assignee"}]
        assert body["tasklists"] == [{"tasklist_guid": TASKLIST}]
        return httpx.Response(200, json={"code": 0, "data": {"task": {
            "guid": REMOTE_GUID, "url": f"https://applink.feishu.cn/client/todo/detail?guid={REMOTE_GUID}",
        }}})

    rig.transport["handler"] = handle
    preview = request(rig, "POST", base + "/preview")
    assert rig.calls == [] and preview["payload"]["summary"] == task["title"]
    send = {"expected_version": preview["task_version"], "expected_payload_hash": preview["payload_hash"]}
    request(rig, "POST", base, status=409, json={**send, "expected_payload_hash": "0" * 64})
    assert rig.calls == []
    receipt = request(rig, "POST", base, json=send)
    assert receipt["status"] == "succeeded" and receipt["remote_task_guid"] == REMOTE_GUID
    assert receipt["attempts"] == 1
    assert request(rig, "POST", base, json=send) == receipt
    assert request(rig, "GET", base) == receipt
    request(rig, "POST", base, headers=OTHER, status=404, json=send)
    assert len(rig.calls) == 2  # One token request and one create, never a real endpoint.
    serialized = json.dumps([preview, receipt, request(rig, "GET", f"{PREFIX}/config")])
    for secret in ("private-feishu-secret", "private-access-token", *TOKENS.values()):
        assert secret not in serialized


def test_invalid_import_has_no_partial_meeting_and_scope_is_checked_first(rig):
    work = project(rig)
    pid = work["project_id"]
    for headers, project_id, expected in ((AUTH, "missing-project", 404), (OTHER, pid, 404)):
        request(rig, "POST", f"{PREFIX}/meetings", headers=headers, status=expected,
                json={**MEETING, "project_id": project_id, "idempotency_key": "bad-import"})
    assert request(rig, "GET", f"{PREFIX}/meetings") == []
    assert request(rig, "GET", f"{PREFIX}/meetings", headers=OTHER) == []
    request(rig, "POST", f"{PREFIX}/meetings", status=422,
            json={**MEETING, "project_id": pid, "meeting_date": "private-invalid-date"})
    assert request(rig, "GET", f"{PREFIX}/meetings") == []
    with rig.app.state.store._connection() as db:
        assert db.execute("SELECT COUNT(*) FROM external_imports").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM meeting_projects").fetchone()[0] == 0


class FailOnceActions(FakeModel):
    def __init__(self, fail=True):
        self.fail = fail

    def complete(self, stage, payload):
        if stage == "extract_window" and self.fail:
            self.fail = False
            raise RuntimeError("private-provider-error")
        return super().complete(stage, payload)


class PausedFirstPlan(FakeModel):
    def __init__(self):
        self.started, self.release = Event(), Event()
        self.paused = False

    def complete(self, stage, payload):
        if stage == "plan" and not self.paused:
            self.paused = True
            self.started.set()
            if not self.release.wait(8):
                raise RuntimeError("offline test did not release the worker")
        return super().complete(stage, payload)


def test_active_job_replays_only_registered_key_and_rejects_new_key(app_factory):
    model = PausedFirstPlan()
    with app_factory(model) as current:
        source = meeting(current, project(current)["project_id"])
        path = f"{PREFIX}/meetings/{source['meeting_id']}/analyze"
        try:
            first = request(current, "POST", path, status=202, json={"idempotency_key": "registered"})
            assert model.started.wait(2)
            again = request(current, "POST", path, status=202, json={"idempotency_key": "registered"})
            assert again["job_id"] == first["job_id"]
            busy = request(current, "POST", path, status=409, json={"idempotency_key": "unregistered"})
            assert busy["code"] == "meeting_analysis_busy"
            request(current, "POST", f"{PREFIX}/meetings/{source['meeting_id']}/questions", status=409,
                    json={"idempotency_key": "registered", "question": "另一个问题"})
            # Reads remain available while the fake model holds the workflow lock.
            assert request(current, "GET", f"{PREFIX}/jobs/{first['job_id']}")["status"] == "running"
        finally:
            model.release.set()
        done = wait_job(current, first["job_id"])
        repeated = request(current, "POST", path, status=202, json={"idempotency_key": "registered"})
        assert repeated["job_id"] == done["job_id"]
        with current.app.state.store._connection() as db:
            assert db.execute("SELECT COUNT(*) FROM product_jobs").fetchone()[0] == 1


def test_failed_job_retry_after_restart_reuses_run_ids_and_persistent_budget(app_factory):
    with app_factory(FailOnceActions()) as first:
        source = meeting(first, project(first)["project_id"])
        failed = analyze(first, source["meeting_id"], expected="failed")
        ids = (failed["run_id"], failed["summary_run_id"])
        original = {run_id: first.app.state.store.get_refactor_run("alpha", run_id)["budget"] for run_id in ids}
        assert original[ids[0]]["model_calls"]["used"] > 0
        assert "private-provider-error" not in json.dumps(failed)
    with app_factory(FailOnceActions(fail=False)) as resumed:
        request(resumed, "POST", f"{PREFIX}/jobs/{failed['job_id']}/retry", status=202)
        done = wait_job(resumed, failed["job_id"])
        assert (done["run_id"], done["summary_run_id"]) == ids
        budgets = {run_id: resumed.app.state.store.get_refactor_run("alpha", run_id)["budget"] for run_id in ids}
        assert budgets[ids[1]] == original[ids[1]]  # Completed summary was not regenerated.
        assert budgets[ids[0]]["model_calls"]["used"] > original[ids[0]]["model_calls"]["used"]
        for kind, before in original[ids[0]].items():
            assert budgets[ids[0]][kind]["limit"] == before["limit"]
            assert budgets[ids[0]][kind]["used"] >= before["used"]
        request(resumed, "POST", f"{PREFIX}/jobs/{failed['job_id']}/retry", status=202)
        assert resumed.app.state.store.get_refactor_run("alpha", ids[0])["budget"] == budgets[ids[0]]


def test_restart_marks_unfinished_job_interrupted_without_repeating_completed_runs(app_factory):
    with app_factory() as first:
        source = meeting(first, project(first)["project_id"])
        done = analyze(first, source["meeting_id"])
        ids = (done["run_id"], done["summary_run_id"])
        budgets = {run_id: first.app.state.store.get_refactor_run("alpha", run_id)["budget"] for run_id in ids}
        # Simulate persisted runs with the worker's final job update not committed.
        with first.app.state.store._connection(write=True) as db:
            db.execute("UPDATE product_jobs SET status='running',phase='actions' WHERE job_id=?", (done["job_id"],))
    with app_factory() as second:
        interrupted = request(second, "GET", f"{PREFIX}/jobs/{done['job_id']}")
        assert interrupted["status"] == "interrupted"
        request(second, "POST", f"{PREFIX}/jobs/{done['job_id']}/retry", status=202)
        replay = wait_job(second, done["job_id"])
        assert (replay["run_id"], replay["summary_run_id"]) == ids
        assert {run_id: second.app.state.store.get_refactor_run("alpha", run_id)["budget"] for run_id in ids} == budgets


def test_product_revision_preview_delivery_and_current_overview_are_consistent(rig):
    source = meeting(rig, project(rig)["project_id"])
    first = analyze(rig, source["meeting_id"])
    assert first["delivery"]["readiness"] == "ready_for_approval"
    base = f"{PREFIX}/jobs/{first['job_id']}"
    patch = {"base_revision": 1, "requirements": {"summary": "概括最终决定和未解决问题。"}}
    with rig.app.state.store._connection() as db:
        before_count = db.execute("SELECT COUNT(*) FROM product_jobs").fetchone()[0]
    preview = request(rig, "POST", base + "/revision-preview", json=patch)
    assert preview["reuse_phases"] == ["actions"] and preview["rerun_phases"] == ["summary"]
    with rig.app.state.store._connection() as db:
        assert db.execute("SELECT COUNT(*) FROM product_jobs").fetchone()[0] == before_count
    request(rig, "POST", base + "/revision-preview", headers=OTHER, json=patch, status=404)
    revision = {**patch, "reason": "更新纪要需求", "idempotency_key": "job-revision-http"}
    started = request(rig, "POST", base + "/revisions", json=revision, status=202)
    second = wait_job(rig, started["job_id"])
    assert second["revision"] == 2 and second["run_id"] == first["run_id"]
    assert second["summary_run_id"] != first["summary_run_id"]
    assert request(rig, "POST", base + "/revisions", json=revision, status=202)["job_id"] == second["job_id"]
    request(rig, "POST", base + "/revisions", json={**revision, "idempotency_key": "stale-http"}, status=409)
    overview = request(rig, "GET", f"{PREFIX}/meetings/{source['meeting_id']}/overview")
    assert overview["jobs"][0]["job_id"] == second["job_id"]
    assert overview["latest_run"]["run_id"] == second["run_id"]
    assert overview["summary"]["run_id"] == second["summary_run_id"]
    listing = request(rig, "GET", f"{PREFIX}/meetings")
    assert listing[0]["latest_job"]["job_id"] == second["job_id"]
    assert listing[0]["delivery"] == second["delivery"]
    assert rig.calls == []


def test_question_revisions_are_scoped_and_never_create_action_runs(rig):
    source = meeting(rig, project(rig)["project_id"])
    started = request(rig, "POST", f"{PREFIX}/meetings/{source['meeting_id']}/questions", status=202,
                      json={"question": "整理测试记录由谁负责？", "idempotency_key": "question-initial"})
    first = wait_job(rig, started["job_id"])
    path = f"{PREFIX}/jobs/{first['job_id']}/revisions"
    request(rig, "POST", path, status=422, json={"base_revision": 1, "requirements": {}, "reason": "空输入"})
    request(rig, "POST", path, status=422, json={
        "base_revision": 1, "requirements": {"actions": "整理行动"}, "reason": "不允许改变任务类型"})
    request(rig, "POST", path, status=422, json={
        "base_revision": 1, "requirements": {"question": "  "}, "reason": "空白"})
    second = request(rig, "POST", path, status=202, json={
        "base_revision": 1, "requirements": {"question": "整理测试记录的截止日期？"},
        "reason": "改问日期", "idempotency_key": "question-revised"})
    second = wait_job(rig, second["job_id"])
    assert second["run_id"] != first["run_id"]
    assert second["producer_plan"]["tasks"][0]["phase"] == "question"
    assert all(run["mode"] == "qa" for run in request(
        rig, "GET", f"{PREFIX}/meetings/{source['meeting_id']}/overview")["runs"])
    assert request(rig, "GET", f"{PREFIX}/tasks") == []
