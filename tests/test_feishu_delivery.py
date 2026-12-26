import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event

import httpx
import pytest

from meeting_agent.feishu_delivery import FeishuConfig, FeishuDeliveryService, _calendar_due
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store

TASKLIST = "ae4f0d2a-3154-446d-8b53-1a5d71b10766"
GUID = "14a5bd28-6da5-41e7-af87-0c18cde80552"
REMOTE_URL = f"https://applink.feishu.cn/client/todo/detail?guid={GUID}"
CONFIG = FeishuConfig("cli_test_only", "test-secret-never-public", TASKLIST)


@pytest.fixture
def prepared(tmp_path):
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("alpha", MeetingInput(
        title="研发例会", transcript="小王：我负责更新接口，2026-10-09 提交。",
        meeting_date="2026-10-08", meeting_timezone="Asia/Shanghai",
    ))
    project = store.create_project("alpha", "产品迭代")
    store.attach_meeting("alpha", project["project_id"], meeting["meeting_id"])
    member = store.add_project_member("alpha", project["project_id"], "小王",
                                      feishu_open_id="ou_testowner")
    run = store.create_run("alpha", RunRequest(
        meeting_id=meeting["meeting_id"], question="列出行动", mode="actions",
    ))[0]
    proposal = store.save_proposal("alpha", run["run_id"], [{
        "title": "更新接口", "owner": "小王", "due_date": "2026-10-09",
        "citations": [{"chunk_id": store.get_chunks("alpha", meeting["meeting_id"])[0].chunk_id,
                       "quote": meeting["transcript"]}],
    }])
    store.decide_proposal("alpha", run["run_id"], proposal["proposal_hash"], "approve")
    task = store.execute_proposal("alpha", run["run_id"], proposal["proposal_hash"])[0]
    yield store, task, project, member
    store.close()


def make_service(store, handler, config=CONFIG):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return FeishuDeliveryService(store, config, client=client)


def success_handler(request):
    assert request.url.host == "open.feishu.cn"
    if request.url.path.endswith("/tenant_access_token/internal"):
        assert json.loads(request.content) == {
            "app_id": CONFIG.app_id, "app_secret": CONFIG.app_secret,
        }
        return httpx.Response(200, json={"code": 0, "tenant_access_token": "test-token", "expire": 7200})
    assert request.headers["authorization"] == "Bearer test-token"
    return httpx.Response(200, json={"code": 0, "data": {"task": {"guid": GUID, "url": REMOTE_URL}}})


def deliver(service, task_id, **overrides):
    preview = service.preview("alpha", task_id)
    args = {"expected_version": preview["task_version"], "actor_id": "reviewer",
            "expected_payload_hash": preview["payload_hash"], **overrides}
    return service.deliver("alpha", task_id, **args)


def test_preview_never_calls_provider_and_binds_exact_fields(prepared):
    store, task, _, _ = prepared

    def unexpected(_request):
        pytest.fail("preview must be read-only and offline")

    service = make_service(store, unexpected)
    preview = service.preview("alpha", task["task_id"])
    payload = preview["payload"]
    assert payload["summary"] == "更新接口"
    assert payload["members"] == [{"id": "ou_testowner", "type": "user", "role": "assignee"}]
    assert payload["tasklists"] == [{"tasklist_guid": TASKLIST}]
    assert "小王：我负责更新接口" in payload["description"]
    assert payload["due"] == {"timestamp": "1791504000000", "is_all_day": True}
    assert service.preview("alpha", task["task_id"]) == preview
    assert service.get_delivery("alpha", task["task_id"]) is None
    assert CONFIG.app_secret not in json.dumps(preview)
    assert CONFIG.app_secret not in repr(CONFIG)


def test_success_and_restart_return_receipt_without_duplicate_post(prepared):
    store, task, _, _ = prepared
    calls = []

    def handler(request):
        calls.append(request)
        return success_handler(request)

    service = make_service(store, handler)
    receipt = deliver(service, task["task_id"])
    assert receipt["status"] == "succeeded"
    assert receipt["remote_task_guid"] == GUID
    assert receipt["remote_url"] == REMOTE_URL
    assert receipt["attempts"] == 1
    assert not receipt["can_retry"]
    assert "app_id" not in receipt and "payload" not in receipt
    assert deliver(service, task["task_id"]) == receipt
    restarted_store = Store(store.path)
    restarted = make_service(restarted_store, handler)
    assert deliver(restarted, task["task_id"]) == receipt
    assert len(calls) == 2  # One auth and one create.
    assert calls[1].url.params["user_id_type"] == "open_id"
    assert len(service.list_events("alpha", task["task_id"])) == 2
    assert service.list_deliveries("other") == []


def test_task_version_and_mapping_are_bound_to_preview(prepared):
    store, task, project, member = prepared
    service = make_service(store, lambda _: pytest.fail("must fail before network"))
    preview = service.preview("alpha", task["task_id"])
    store.update_project_member("alpha", project["project_id"], member["member_id"],
                               {"feishu_open_id": "ou_newowner"})
    with pytest.raises(Conflict, match="映射已变更"):
        service.deliver("alpha", task["task_id"], 1, "reviewer", preview["payload_hash"])
    changed = store.update_task_progress("alpha", task["task_id"], 1,
                                         {"title": "更新接口文档"}, "补充范围")
    assert changed["version"] == 2
    with pytest.raises(Conflict, match="任务已变更"):
        service.deliver("alpha", task["task_id"], 1, "reviewer", preview["payload_hash"])
    assert service.get_delivery("alpha", task["task_id"]) is None


@pytest.mark.parametrize("status", ["blocked", "completed", "cancelled"])
def test_ineligible_states_cannot_deliver(prepared, status):
    store, task, _, _ = prepared
    patch = {"status": status}
    if status == "blocked":
        patch["blocked_reason"] = "等待联调"
    store.update_task_progress("alpha", task["task_id"], 1, patch, "人工更新")
    service = make_service(store, lambda _: pytest.fail("must fail before network"))
    with pytest.raises(Forbidden):
        service.preview("alpha", task["task_id"])


def test_scope_config_and_mapping_fail_closed(prepared):
    store, task, _, _ = prepared
    service = make_service(store, lambda _: pytest.fail("must fail before network"), FeishuConfig())
    assert service.status()["missing"] == ["FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_TASKLIST_GUID"]
    with pytest.raises(Conflict) as exc:
        service.preview("alpha", task["task_id"])
    assert exc.value.code == "feishu_not_configured"
    with pytest.raises(NotFound):
        service.preview("other", task["task_id"])
    with pytest.raises(NotFound):
        service.get_delivery("other", task["task_id"])
    with pytest.raises(NotFound):
        service.deliver("other", task["task_id"], 1, "reviewer", "anything")
    with pytest.raises(NotFound):
        service.list_events("other", task["task_id"])
    service = make_service(store, lambda _: pytest.fail("must fail before network"))
    store.update_task_progress("alpha", task["task_id"], 1, {"owner": "小李"}, "负责人变更")
    with pytest.raises(Conflict) as exc:
        service.preview("alpha", task["task_id"])
    assert exc.value.code == "feishu_member_mapping_required"


def test_condition_release_uses_audited_current_state(prepared):
    store, task, _, _ = prepared
    with store._connection(write=True) as connection:
        connection.execute("UPDATE tasks SET status='blocked_condition' WHERE task_id=?", (task["task_id"],))
        connection.execute("INSERT INTO task_metadata VALUES(?,?)", (task["task_id"], json.dumps({
            "condition": "评审通过后", "condition_status": "unknown",
        })))
    service = make_service(store, success_handler)
    with pytest.raises(Forbidden):
        service.preview("alpha", task["task_id"])
    released = store.update_task_progress("alpha", task["task_id"], 1,
                                          {"condition_resolution": "fulfilled"}, "评审已通过")
    assert released["approved"]["condition_status"] == "unknown"
    assert not released["condition_unresolved"]
    preview = service.preview("alpha", task["task_id"])
    assert preview["task_version"] == 2
    assert "前置条件（已确认）：评审通过后" in preview["payload"]["description"]
    assert deliver(service, task["task_id"])["status"] == "succeeded"


def test_known_rejection_can_retry_same_frozen_payload(prepared):
    store, task, _, _ = prepared
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            posts.append(json.loads(request.content))
            if len(posts) == 1:
                return httpx.Response(403, json={"code": 1470403, "msg": CONFIG.app_secret})
        return success_handler(request)

    service = make_service(store, handler)
    failed = deliver(service, task["task_id"])
    assert failed["status"] == "failed" and failed["can_retry"]
    assert CONFIG.app_secret not in json.dumps(failed)
    succeeded = deliver(service, task["task_id"])
    assert succeeded["status"] == "succeeded" and succeeded["attempts"] == 2
    assert posts[0] == posts[1]


def test_failed_delivery_correction_requires_new_version_and_preview(prepared):
    store, task, _, _ = prepared
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            posts.append(json.loads(request.content))
            if len(posts) == 1:
                return httpx.Response(400, json={"code": 1470400})
        return success_handler(request)

    service = make_service(store, handler)
    original_preview = service.preview("alpha", task["task_id"])
    failed = deliver(service, task["task_id"])
    assert failed["status"] == "failed"
    store.update_task_progress("alpha", task["task_id"], 1, {"title": "重新命名"}, "更正标题")
    with pytest.raises(Conflict) as exc:
        service.deliver("alpha", task["task_id"], 1, "reviewer", original_preview["payload_hash"])
    assert exc.value.code == "task_version_conflict"
    with pytest.raises(Conflict) as exc:
        service.deliver("alpha", task["task_id"], 2, "reviewer", original_preview["payload_hash"])
    assert exc.value.code == "feishu_preview_conflict"
    corrected = deliver(service, task["task_id"])
    assert corrected["status"] == "succeeded"
    assert corrected["supersedes_delivery_id"] == failed["delivery_id"]
    assert corrected["task_version"] == 2
    assert posts[0]["summary"] != posts[1]["summary"]
    assert posts[0]["client_token"] != posts[1]["client_token"]


def test_known_bad_mapping_can_be_corrected_with_explicit_new_preview(prepared):
    store, task, project, member = prepared
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            payload = json.loads(request.content)
            posts.append(payload)
            if payload["members"][0]["id"] == "ou_testowner":
                return httpx.Response(400, json={"code": 1470400, "msg": "invalid member"})
        return success_handler(request)

    service = make_service(store, handler)
    first_preview = service.preview("alpha", task["task_id"])
    failed = deliver(service, task["task_id"])
    assert failed["status"] == "failed"
    store.update_project_member("alpha", project["project_id"], member["member_id"],
                               {"feishu_open_id": "ou_correctowner"})
    with pytest.raises(Conflict) as exc:
        service.deliver("alpha", task["task_id"], 1, "reviewer", first_preview["payload_hash"])
    assert exc.value.code == "feishu_preview_conflict"
    assert len(posts) == 1
    new_preview = service.preview("alpha", task["task_id"])
    assert new_preview["supersedes_delivery_id"] == failed["delivery_id"]
    corrected = service.deliver("alpha", task["task_id"], 1, "corrector", new_preview["payload_hash"])
    assert corrected["status"] == "succeeded"
    assert corrected["supersedes_delivery_id"] == failed["delivery_id"]
    assert corrected["delivery_id"] != failed["delivery_id"]
    assert corrected["actor_id"] == "corrector"
    assert corrected["attempts"] == 1
    assert posts[0]["client_token"] != posts[1]["client_token"]
    assert posts[1] == new_preview["payload"]
    event = next(event for event in service.list_events("alpha", task["task_id"])
                 if event["event"] == "failed_delivery_superseded")
    assert event["actor_id"] == "corrector"
    assert event["detail"]["previous_receipt"] == failed
    assert event["detail"]["previous_payload"] == posts[0]
    assert event["detail"]["replacement_payload_hash"] == corrected["payload_hash"]


@pytest.mark.parametrize("state", ["unknown", "sending", "succeeded"])
def test_unresolved_or_successful_delivery_cannot_be_reset_with_new_preview(prepared, state):
    store, task, project, member = prepared
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            posts.append(json.loads(request.content))
            if state == "unknown":
                raise httpx.ReadTimeout("unknown result", request=request)
        return success_handler(request)

    service = make_service(store, handler)
    original = deliver(service, task["task_id"])
    if state == "sending":
        with store._connection(write=True) as connection:
            connection.execute("UPDATE feishu_deliveries SET status='sending'")
    store.update_project_member("alpha", project["project_id"], member["member_id"],
                               {"feishu_open_id": "ou_correctowner"})
    new_preview = service.preview("alpha", task["task_id"])
    assert new_preview["supersedes_delivery_id"] is None
    current = service.deliver("alpha", task["task_id"], 1, "reviewer", new_preview["payload_hash"])
    assert current["status"] == state
    assert current["delivery_id"] == original["delivery_id"]
    assert current["payload_hash"] == original["payload_hash"]
    assert len(posts) == 1
    assert not any(event["event"] == "failed_delivery_superseded"
                   for event in service.list_events("alpha", task["task_id"]))


@pytest.mark.parametrize("failure", ["timeout", "500", "invalid_json", "bad_guid", "numeric_guid", "unknown_code", "malformed_data"])
def test_uncertain_create_is_never_reposted_even_after_restart(prepared, failure):
    store, task, _, _ = prepared
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            posts.append(json.loads(request.content))
            if failure == "timeout":
                raise httpx.ReadTimeout(CONFIG.app_secret, request=request)
            if failure == "500":
                return httpx.Response(500, json={"code": 1470500})
            if failure == "invalid_json":
                return httpx.Response(200, text="not json " + CONFIG.app_secret)
            if failure == "bad_guid":
                return httpx.Response(200, json={"code": 0, "data": {"task": {"guid": "nonsense"}}})
            if failure == "numeric_guid":
                return httpx.Response(200, json={"code": 0, "data": {"task": {"guid": 123}}})
            if failure == "malformed_data":
                return httpx.Response(200, json={"code": 0, "data": []})
            return httpx.Response(400, json={"code": 1470422})
        return success_handler(request)

    service = make_service(store, handler)
    receipt = deliver(service, task["task_id"])
    assert receipt["status"] == "unknown" and receipt["needs_reconciliation"]
    assert not receipt["can_retry"]
    assert CONFIG.app_secret not in json.dumps(receipt)
    # Feishu's provider idempotency expires after five minutes. Local state must
    # still block re-POST, even when a new process no longer has a cached token.
    with store._connection(write=True) as conn:
        conn.execute("UPDATE feishu_deliveries SET updated_at=?", ((datetime.now(UTC) - timedelta(days=1)).isoformat(),))
    restarted = make_service(Store(store.path), handler)
    assert deliver(restarted, task["task_id"])["status"] == "unknown"
    assert len(posts) == 1


def test_reconcile_verifies_remote_marker_and_records_actor(prepared):
    store, task, _, _ = prepared
    marker = None
    mismatch = True
    requests = []

    def handler(request):
        nonlocal marker
        requests.append(request)
        if request.method == "POST" and request.url.path.endswith("/tasks"):
            marker = json.loads(request.content)["extra"]
            raise httpx.ReadTimeout("timeout", request=request)
        if request.method == "GET":
            return httpx.Response(200, json={"code": 0, "data": {"task": {
                "guid": GUID, "url": REMOTE_URL, "extra": "unrelated" if mismatch else marker,
            }}})
        return success_handler(request)

    service = make_service(store, handler)
    assert deliver(service, task["task_id"])["status"] == "unknown"
    with pytest.raises(Conflict) as exc:
        service.reconcile("alpha", task["task_id"], GUID, "reconciler")
    assert exc.value.code == "feishu_receipt_mismatch"
    mismatch = False
    receipt = service.reconcile("alpha", task["task_id"], GUID, "reconciler")
    assert receipt["status"] == "succeeded" and receipt["remote_task_guid"] == GUID
    event = service.list_events("alpha", task["task_id"])[-1]
    assert event["event"] == "delivery_reconciled" and event["actor_id"] == "reconciler"
    assert len([req for req in requests if req.method == "POST" and req.url.path.endswith("/tasks")]) == 1


def test_parallel_clicks_cannot_send_two_posts(prepared):
    store, task, _, _ = prepared
    started, release = Event(), Event()
    posts = []

    def handler(request):
        if request.url.path.endswith("/tasks"):
            posts.append(request)
            started.set()
            assert release.wait(timeout=5)
        return success_handler(request)

    service = make_service(store, handler)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(deliver, service, task["task_id"])
        assert started.wait(timeout=5)
        second = pool.submit(deliver, service, task["task_id"])
        try:
            assert second.result(timeout=5)["status"] == "sending"
        finally:
            release.set()
        assert first.result(timeout=5)["status"] == "succeeded"
    assert len(posts) == 1


def test_abandoned_sending_is_unknown_not_retryable(prepared):
    store, task, _, _ = prepared
    service = make_service(store, success_handler)
    deliver(service, task["task_id"])
    with store._connection(write=True) as connection:
        connection.execute("UPDATE feishu_deliveries SET status='sending',updated_at=?,remote_task_guid=NULL,remote_url=NULL",
                           ((datetime.now(UTC) - timedelta(minutes=10)).isoformat(),))
    restarted = make_service(Store(store.path), lambda _: pytest.fail("no resend after crash"))
    receipt = deliver(restarted, task["task_id"])
    assert receipt["status"] == "unknown"
    assert receipt["error_code"] == "feishu_interrupted"
    assert not receipt["can_retry"]


def test_auth_failure_is_safe_to_retry_and_never_creates_task(prepared):
    store, task, _, _ = prepared
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(400, json={"code": 10003, "msg": CONFIG.app_secret})

    service = make_service(store, handler)
    result = deliver(service, task["task_id"])
    assert result["status"] == "failed"
    assert len(requests) == 1 and requests[0].url.path.endswith("/tenant_access_token/internal")
    assert CONFIG.app_secret not in json.dumps(service.list_events("alpha", task["task_id"]))


def test_date_conversion_rejects_guesses_and_preserves_timezones():
    assert _calendar_due(None, None) is None
    assert _calendar_due("2026-10-09T17:00:00+08:00", None) == {
        "timestamp": str(int(datetime(2026, 10, 9, 9, tzinfo=UTC).timestamp() * 1000)), "is_all_day": False,
    }
    assert _calendar_due("2026-10-09T17:00:00", "Asia/Shanghai") == _calendar_due("2026-10-09T17:00:00+08:00", None)
    for value, zone in [("下周五", "Asia/Shanghai"), ("2026-10-09T17:00:00", None),
                        ("2026-11-01T01:30:00", "America/New_York"),
                        ("2026-03-08T02:30:00", "America/New_York")]:
        with pytest.raises(Conflict):
            _calendar_due(value, zone)


def test_config_uses_server_dotenv_but_explicit_mapping_is_isolated(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("FEISHU_APP_ID=cli_file\nFEISHU_APP_SECRET=file-secret\nFEISHU_TASKLIST_GUID=" + TASKLIST)
    monkeypatch.setenv("FEISHU_APP_ID", "cli_process")
    monkeypatch.delenv("FEISHU_APP_SECRET", raising=False)
    monkeypatch.delenv("FEISHU_TASKLIST_GUID", raising=False)
    config = FeishuConfig.from_env(env_file=path)
    assert config.app_id == "cli_process" and config.app_secret == "file-secret"
    assert FeishuConfig.from_env({}).missing() == ["FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_TASKLIST_GUID"]


def test_valid_source_link_and_untrusted_receipt_link(prepared):
    store, task, _, _ = prepared

    def handler(request):
        if request.url.path.endswith("/tasks"):
            return httpx.Response(200, json={"code": 0, "data": {"task": {
                "guid": GUID, "url": "javascript:alert(1)",
            }}})
        return success_handler(request)

    config = FeishuConfig(CONFIG.app_id, CONFIG.app_secret, TASKLIST, "https://meetings.example.com")
    service = make_service(store, handler, config)
    assert "https://meetings.example.com/#/meetings/" in service.preview("alpha", task["task_id"])["payload"]["description"]
    assert deliver(service, task["task_id"])["remote_url"] is None
