"""Execute offline HTTP product journeys and save independently inspectable evidence.

This is an engineering/scripted_user_proxy benchmark, not a study of human
usability or model quality. Each case uses the real FastAPI/Workflow/SQLite stack,
synthetic transcripts, a deterministic FakeModel, and mocked Feishu transport.
The fixtures and assertions are fixed; generated IDs and worker poll counts vary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import traceback
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from meeting_agent.api import create_app  # noqa: E402
from meeting_agent.config import Settings  # noqa: E402
from meeting_agent.feishu_delivery import FeishuConfig, FeishuDeliveryService  # noqa: E402
from meeting_agent.provider import FakeModel  # noqa: E402

PREFIX = "/v1/product"
TOKENS = {"alpha": "synthetic-journey-alpha-0123456789", "beta": "synthetic-journey-beta-0123456789"}
TASKLIST = "ae4f0d2a-3154-446d-8b53-1a5d71b10766"
REMOTE_GUID = "14a5bd28-6da5-41e7-af87-0c18cde80552"
FIXTURE = {
    "title": "发布准备例会", "meeting_date": "2026-10-08", "meeting_timezone": "Asia/Shanghai",
    "transcript": "[10:00] 主持人：行动：整理测试记录；负责人：李明；截止：2026-10-12。\n"
                  "[10:01] 主持人：此句仅原文可见 JOURNEY_PRIVATE_TRANSCRIPT。",
}
LIMITATIONS = [
    "No real model: fixture extraction and semantic acceptance are scripted; results do not measure understanding accuracy.",
    "No real users or browser automation: operation counts are scripted HTTP proxies, not measured human time or satisfaction.",
    "No live Feishu: timeout and reconciliation responses are controlled transport fixtures, not provider interoperability proof.",
    "Small predefined synthetic cases; passing does not establish production readiness, coverage of all failures, or multi-user scalability.",
]


class JourneyModel(FakeModel):
    """One injected extraction failure or one missing-owner fixture; no inference."""

    def __init__(self, *, fail_once=False, missing_owner=False):
        self.fail_once, self.missing_owner = fail_once, missing_owner
        self.calls = Counter()

    def _fixture_actions(self, units):
        actions = super()._fixture_actions(units)
        if self.missing_owner:
            for action in actions:
                if action["owner"] == "待确认":
                    action["owner"] = None
                    action["field_support"].pop("owner", None)
        return actions

    def complete(self, stage, payload):
        self.calls[stage] += 1
        if stage == "extract_window" and self.fail_once:
            self.fail_once = False
            raise RuntimeError("synthetic one-time provider failure")
        return super().complete(stage, payload)


class JourneyRig:
    def __init__(self, directory, model):
        self.directory, self.model = Path(directory), model
        self.steps, self.assertions, self.snapshots, self.outbound = [], [], {}, []
        self.meeting_inputs = []
        self.config = FeishuConfig.from_env({})
        self.remote_handler = None
        self.resources = ExitStack()
        self.client = None

    def __enter__(self):
        try:
            # Ignore both process secrets/options and .env. Prohibit socket
            # connections as a second boundary behind the explicit MockTransport.
            self.resources.enter_context(patch.dict(os.environ, {}, clear=True))
            self.resources.enter_context(patch("socket.socket.connect", side_effect=AssertionError("real network forbidden")))
            self.resources.enter_context(patch("socket.socket.connect_ex", side_effect=AssertionError("real network forbidden")))
            self.http = self.resources.enter_context(httpx.Client(transport=httpx.MockTransport(self._outbound)))
            self.resources.enter_context(patch("meeting_agent.api.FeishuDeliveryService", self._delivery))
            self.settings = Settings(_env_file=None, provider="fake", data_dir=self.directory,
                                     api_tokens=TOKENS, retrieval_mode="bm25", jev_mode="off")
            self._open()
            return self
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def _delivery(self, store):
        return FeishuDeliveryService(store, self.config, client=self.http)

    def _outbound(self, request):
        self.outbound.append({"method": request.method, "host": request.url.host, "path": request.url.path})
        if self.remote_handler is None:
            raise AssertionError("unexpected external transport request")
        return self.remote_handler(request)

    def _open(self):
        self.app = create_app(self.settings, self.model)
        self.client = TestClient(self.app)
        self.client.__enter__()

    def restart(self):
        self.client.__exit__(None, None, None)
        self.client = None
        self._open()
        self.steps.append({"kind": "restart", "operation": "close and reopen app with the same SQLite files"})

    def __exit__(self, *exc):
        try:
            if self.client is not None:
                self.client.__exit__(*exc)
                self.client = None
        finally:
            self.resources.__exit__(*exc)

    def check(self, name, condition, observed=None):
        self.assertions.append({"name": name, "passed": bool(condition), "observed": observed})
        if not condition:
            raise AssertionError(f"{name}: {observed!r}")

    def request(self, method, path, *, expected=200, kind="user_operation", scope="alpha", **kwargs):
        headers = {} if scope is None else {"X-API-Key": TOKENS[scope]}
        headers.update(kwargs.pop("headers", {}))
        safe_path = "/v1/shared/[share-token]" if path.startswith("/v1/shared/") else path
        step = {"kind": kind, "method": method, "path": safe_path, "expected_status": expected}
        self.steps.append(step)
        try:
            response = self.client.request(method, path, headers=headers, **kwargs)
        except Exception as error:
            step.update({"passed": False, "exception_type": type(error).__name__})
            raise
        step.update({"status": response.status_code, "passed": response.status_code == expected})
        try:
            data = response.json()
        except ValueError:
            data = {"non_json_response": True}
        if isinstance(data, dict) and ("code" in data or "detail" in data):
            step["response_error"] = data.get("code", data.get("detail"))
        if response.status_code != expected:
            raise AssertionError(f"{method} {safe_path}: expected {expected}, got {response.status_code}: {data!r}")
        return data

    def snapshot(self, name):
        tasks = self.request("GET", f"{PREFIX}/tasks", kind="verification")
        fields = ("task_id", "meeting_id", "run_id", "project_id", "proposal_hash", "title", "owner",
                  "due_date", "status", "version", "condition_unresolved", "current", "approved", "history")
        self.snapshots[name] = {
            "task_ids": sorted(task["task_id"] for task in tasks),
            "tasks": [{field: task.get(field) for field in fields} for task in tasks],
        }
        return tasks

    def project(self):
        return self.request("POST", f"{PREFIX}/projects", expected=201, json={"name": "发布改造"})

    def member(self, project_id, name="李明"):
        return self.request("POST", f"{PREFIX}/projects/{project_id}/members", expected=201, json={
            "name": name, "email": "journey-private@example.test", "feishu_open_id": "ou_journeyowner",
        })

    def meeting(self, project_id, *, key="import-first", **changes):
        payload = {
            **FIXTURE, **changes, "project_id": project_id, "idempotency_key": key,
        }
        self.meeting_inputs.append(payload)
        return self.request("POST", f"{PREFIX}/meetings", expected=201, json=payload)

    def wait_job(self, job_id, expected="completed"):
        # Polling is bounded and excluded from the scripted user operation count.
        deadline = time.monotonic() + 15
        for _ in range(300):
            result = self.request("GET", f"{PREFIX}/jobs/{job_id}", kind="poll")
            if result["status"] not in {"queued", "running"}:
                self.check("analysis job reached expected terminal state", result["status"] == expected,
                           {"expected": expected, "actual": result["status"]})
                return result
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        raise TimeoutError("offline product worker did not finish within bounded polling budget")

    def analyze(self, meeting_id, *, key="analysis-first", expected="completed"):
        start = self.request("POST", f"{PREFIX}/meetings/{meeting_id}/analyze", expected=202,
                             json={"idempotency_key": key})
        return self.wait_job(start["job_id"], expected)

    def proposal(self, run_id):
        return self.request("GET", f"/v1/runs/{run_id}/proposal")

    def approve(self, run_id, proposal, *, expected=200):
        return self.request("POST", f"/v1/runs/{run_id}/approval", expected=expected, json={
            "decision": "approve", "revision": proposal["revision"], "proposal_hash": proposal["proposal_hash"],
        })

    def setup_proposal(self):
        project = self.project()
        self.member(project["project_id"])
        meeting = self.meeting(project["project_id"])
        job = self.analyze(meeting["meeting_id"])
        proposal = self.proposal(job["run_id"])
        return project, meeting, job, proposal

    def edit(self, run_id, proposal, values, key="edit-first"):
        self.check("one editable action is present", len(proposal["actions"]) == 1,
                   len(proposal["actions"]))
        self.request("POST", f"/v1/runs/{run_id}/proposal/revisions", expected=201, json={
            "base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
            "patches": {proposal["actions"][0]["item_id"]: values},
            "reason": "脚本模拟会后人工确认", "idempotency_key": key,
        })
        return self.proposal(run_id)


def ready(rig):
    """Retry an extraction failure after restart, correct and approve exactly once."""
    project = rig.project()
    rig.member(project["project_id"], "王芳")
    meeting = rig.meeting(project["project_id"])
    repeated = rig.meeting(project["project_id"])
    rig.check("repeated import keeps meeting identity", repeated["meeting_id"] == meeting["meeting_id"])
    failed = rig.analyze(meeting["meeting_id"], expected="failed")
    rig.check("failure created no task", not rig.snapshot("after_failure"))
    run_ids = (failed["run_id"], failed["summary_run_id"])
    rig.restart()
    rig.request("POST", f"{PREFIX}/jobs/{failed['job_id']}/retry", expected=202)
    done = rig.wait_job(failed["job_id"])
    rig.check("retry preserves action and summary run identities",
              (done["run_id"], done["summary_run_id"]) == run_ids, list(run_ids))
    original = rig.proposal(done["run_id"])
    current = rig.edit(done["run_id"], original, {"owner": "王芳", "title": "整理并核对测试记录"})
    rig.check("correction publishes a new exact version", current["revision"] == original["revision"] + 1
              and current["proposal_hash"] != original["proposal_hash"])
    rig.check("correction has no side effect before approval", not rig.snapshot("before_approval"))
    rig.approve(done["run_id"], current)
    first = rig.snapshot("first_approval")
    rig.approve(done["run_id"], current)
    second = rig.snapshot("repeated_approval")
    rig.check("repeated approval keeps exactly one task", len(first) == len(second) == 1
              and first[0]["task_id"] == second[0]["task_id"])
    rig.check("human corrections reach task with provenance", second[0]["owner"] == "王芳"
              and second[0]["title"] == "整理并核对测试记录"
              and second[0]["approved"]["field_support"]["owner"]["origin"] == "human_override")


def needsownerhumanrepair(rig):
    """Complete a missing owner without inventing meeting provenance."""
    project = rig.project()
    rig.member(project["project_id"])
    meeting = rig.meeting(project["project_id"], transcript=(
        "[10:00] 主持人：行动：核对发布清单；负责人：待确认；截止：2026-10-12。"
    ))
    job = rig.analyze(meeting["meeting_id"])
    proposal = rig.proposal(job["run_id"])
    rig.check("missing owner creates editable review state", proposal["status"] == "needs_review"
              and job["run"]["status"] == "needs_review"
              and proposal["actions"][0]["owner"] is None, proposal["status"])
    rig.check("missing owner creates no task", not rig.snapshot("needs_review"))
    blocked = rig.approve(job["run_id"], proposal, expected=409)
    rig.check("incomplete proposal blocks execution", bool(blocked.get("code")), blocked.get("code"))
    repaired = rig.edit(job["run_id"], proposal, {"owner": "李明"})
    rig.check("human repair reaches approval", repaired["status"] == "awaiting_approval", repaired["status"])
    rig.check("repair preserves original source citations",
              repaired["actions"][0]["citations"] == proposal["actions"][0]["citations"])
    rig.approve(job["run_id"], repaired)
    tasks = rig.snapshot("repaired_and_approved")
    rig.check("repair creates one task with human-origin owner", len(tasks) == 1
              and tasks[0]["owner"] == "李明"
              and tasks[0]["approved"]["field_support"]["owner"]["origin"] == "human_override")


def cancel_stale(rig):
    """A stale tab cannot approve; cancellation survives restart and retry."""
    _, _, job, original = rig.setup_proposal()
    current = rig.edit(job["run_id"], original, {"title": "补全并核对测试记录"})
    error = rig.approve(job["run_id"], original, expected=409)
    rig.check("stale approval reports conflict", bool(error.get("code")), error.get("code"))
    rig.check("stale approval cannot create a task", not rig.snapshot("after_stale_approval"))
    cancelled = rig.request("POST", f"/v1/runs/{job['run_id']}/cancel", json={
        "base_revision": current["revision"], "base_hash": current["proposal_hash"],
        "reason": "脚本模拟用户取消本次执行",
    })
    rig.check("cancellation is explicit", cancelled["status"] == "cancelled", cancelled["status"])
    rig.restart()
    denied = rig.approve(job["run_id"], current, expected=403)
    rig.check("cancelled run cannot execute", denied.get("code") == "run_terminal", denied.get("code"))
    retried = rig.request("POST", f"/v1/runs/{job['run_id']}/retry")
    rig.check("retry does not revive cancellation", retried["status"] == "cancelled", retried["status"])
    rig.check("cancelled journey leaves zero tasks", not rig.snapshot("after_cancel_retry"))


def nextmeeting(rig):
    """Carry progress and changed decisions forward; share a restricted view."""
    project, first_meeting, job, proposal = rig.setup_proposal()
    pid = project["project_id"]
    rig.approve(job["run_id"], proposal)
    first = rig.snapshot("approved")[0]
    task_path = f"{PREFIX}/tasks/{first['task_id']}"
    update = {"base_version": 1, "patch": {"status": "blocked", "blocked_reason": "等待测试环境"},
              "reason": "负责人在会后补充阻塞原因", "idempotency_key": "block-task"}
    changed = rig.request("PATCH", task_path, json=update)
    replay = rig.request("PATCH", task_path, json=update)
    rig.check("progress replay does not add versions", changed == replay and changed["version"] == 2)
    rig.request("PATCH", task_path, expected=409, json={**update, "idempotency_key": "stale-progress"})
    previous = rig.request("POST", f"{PREFIX}/projects/{pid}/decisions", expected=201, json={
        "meeting_id": first_meeting["meeting_id"], "title": "周五发布", "detail": "人工记录决定",
    })
    second = rig.meeting(pid, key="import-second", title="下次例会", meeting_date="2026-10-15",
                         transcript="主持人：原周五发布改为下周二，测试环境仍未准备好。")
    replacement = rig.request("POST", f"{PREFIX}/projects/{pid}/decisions", expected=201, json={
        "meeting_id": second["meeting_id"], "title": "下周二发布", "detail": "人工确认替代关系",
        "supersedes_id": previous["decision_id"],
    })
    rig.restart()
    agenda = rig.request("GET", f"{PREFIX}/projects/{pid}/agenda")
    rig.check("same blocked task continues across meetings", [t["task_id"] for t in agenda["blocked_tasks"]]
              == [first["task_id"]] and len(agenda["unfinished_tasks"]) == 1)
    decisions = {d["decision_id"]: d["status"] for d in agenda["decisions"]}
    rig.check("decision history preserves explicit supersession", decisions == {
        previous["decision_id"]: "superseded", replacement["decision_id"]: "active",
    }, decisions)
    rig.check("both source meetings remain visible", {m["meeting_id"] for m in agenda["recent_meetings"]}
              == {first_meeting["meeting_id"], second["meeting_id"]})
    share_base = f"{PREFIX}/projects/{pid}/share-links"
    link = rig.request("POST", share_base, expected=201, json={})
    token = urlsplit(link["url"]).path.rsplit("/", 1)[-1]
    shared = rig.request("GET", f"/v1/shared/{token}", scope=None)
    serialized = json.dumps(shared, ensure_ascii=False)
    excluded = ("JOURNEY_PRIVATE_TRANSCRIPT", "journey-private@example.test", "ou_journeyowner",
                "feishu_open_id", "token_hash", *TOKENS.values())
    rig.check("share view is read-only and excludes private source/member credentials",
              shared["read_only"] and not any(value in serialized for value in excluded))
    rig.request("PATCH", task_path, expected=401, scope=None, headers={"X-API-Key": token}, json=update)
    rig.request("GET", f"{PREFIX}/projects/{pid}", expected=404, scope="beta",
                headers={"X-Workspace-ID": "alpha"})
    rig.request("DELETE", share_base + "/" + link["share_id"])
    rig.request("GET", f"/v1/shared/{token}", expected=404, scope=None)
    finished = rig.request("PATCH", task_path, json={
        "base_version": 2, "patch": {"status": "completed"}, "reason": "环境就绪且任务已验收",
        "idempotency_key": "complete-task",
    })
    rig.check("progress preserves original approved snapshot", finished["approved"] == first["approved"]
              and finished["version"] == 3 and len(finished["history"]) == 2)
    done_agenda = rig.request("GET", f"{PREFIX}/projects/{pid}/agenda")
    rig.check("completion removes task from next agenda", done_agenda["unfinished_tasks"] == [])


def feishu_unknown(rig):
    """An uncertain remote POST is never replayed; matching remote proof resolves it."""
    _, _, job, proposal = rig.setup_proposal()
    rig.approve(job["run_id"], proposal)
    task = rig.snapshot("approved")[0]
    delivery_path = f"{PREFIX}/tasks/{task['task_id']}/delivery"
    absent = rig.request("POST", delivery_path + "/preview", expected=409)
    rig.check("missing configuration makes no outbound request", absent.get("code") == "feishu_not_configured"
              and not rig.outbound)
    rig.config = FeishuConfig.from_env({
        "FEISHU_APP_ID": "cli_offline_journey", "FEISHU_APP_SECRET": "synthetic-journey-feishu-secret",
        "FEISHU_TASKLIST_GUID": TASKLIST, "MEETING_AGENT_PUBLIC_BASE_URL": "https://journey.example.test",
    })
    rig.app.state.feishu.config = rig.config
    remote = {"marker": None, "match": False, "posts": 0}

    def handler(request):
        if request.url.host != "open.feishu.cn":
            raise AssertionError("mock delivery selected an unexpected provider host")
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "synthetic-journey-token", "expire": 7200})
        if request.method == "POST" and request.url.path.endswith("/task/v2/tasks"):
            remote["posts"] += 1
            payload = json.loads(request.content)
            rig.check("delivery contains confirmed title and configured assignee",
                      payload["summary"] == task["title"]
                      and payload["members"] == [{"id": "ou_journeyowner", "type": "user", "role": "assignee"}]
                      and payload["tasklists"] == [{"tasklist_guid": TASKLIST}])
            remote["marker"] = payload["extra"]
            raise httpx.ReadTimeout("synthetic response lost after remote create", request=request)
        if request.method == "GET" and request.url.path.endswith("/task/v2/tasks/" + REMOTE_GUID):
            return httpx.Response(200, json={"code": 0, "data": {"task": {
                "guid": REMOTE_GUID, "extra": remote["marker"] if remote["match"] else "unrelated-task",
                "url": f"https://applink.feishu.cn/client/todo/detail?guid={REMOTE_GUID}",
            }}})
        raise AssertionError(f"unexpected mock endpoint: {request.method} {request.url.path}")

    rig.remote_handler = handler
    preview = rig.request("POST", delivery_path + "/preview")
    rig.check("preview performs no remote mutation", not rig.outbound)
    send = {"expected_version": preview["task_version"], "expected_payload_hash": preview["payload_hash"]}
    unknown = rig.request("POST", delivery_path, json=send)
    rig.check("lost response remains unknown rather than success", unknown["status"] == "unknown"
              and unknown["needs_reconciliation"] and not unknown["can_retry"], unknown["status"])
    rig.restart()
    repeated = rig.request("POST", delivery_path, json=send)
    rig.check("restart and repeated click do not recreate remote task", repeated["status"] == "unknown"
              and remote["posts"] == 1, {"remote_create_posts": remote["posts"]})
    mismatch = rig.request("POST", delivery_path + "/reconcile", expected=409, json={"task_guid": REMOTE_GUID})
    rig.check("unrelated remote task is rejected", mismatch.get("code") == "feishu_receipt_mismatch")
    remote["match"] = True
    receipt = rig.request("POST", delivery_path + "/reconcile", json={"task_guid": REMOTE_GUID})
    rig.check("matching remote receipt resolves unknown state", receipt["status"] == "succeeded"
              and receipt["remote_task_guid"] == REMOTE_GUID and remote["posts"] == 1)
    confirmed_replay = rig.request("POST", delivery_path, json=send)
    rig.check("verified delivery replay remains one remote create", confirmed_replay == receipt and remote["posts"] == 1)
    rig.check("receipt omits configured and token secrets", not any(value in json.dumps(receipt) for value in (
        "synthetic-journey-feishu-secret", "synthetic-journey-token", *TOKENS.values(),
    )))
    rig.snapshots["remote_delivery"] = {"status_before": unknown["status"], "status_after": receipt["status"],
                                          "remote_create_posts": remote["posts"], "task_guid": REMOTE_GUID}


CASES = {
    "ready": (ready, {"fail_once": True}),
    "needsownerhumanrepair": (needsownerhumanrepair, {"missing_owner": True}),
    "cancel_stale": (cancel_stale, {}),
    "nextmeeting": (nextmeeting, {}),
    "feishu_unknown": (feishu_unknown, {}),
}


def run_case(name, directory):
    scenario, options = CASES[name]
    model = JourneyModel(**options)
    rig = JourneyRig(directory, model)
    result = {"name": name, "purpose": scenario.__doc__, "status": "failed",
              "evidence_labels": ["engineering", "scripted_user_proxy"], "failure": None}
    try:
        with rig:
            rig.snapshot("before")
            try:
                scenario(rig)
            finally:
                # Keep actual partial state on a failed journey. Snapshot errors
                # are reported independently and must not overwrite its failure.
                try:
                    rig.snapshot("after")
                except Exception as error:
                    result["snapshot_error"] = {"type": type(error).__name__, "message": str(error)}
            if "snapshot_error" in result:
                raise AssertionError("final snapshot unavailable")
            if any(not item["passed"] for item in rig.assertions) or any(
                step.get("passed") is False for step in rig.steps
            ):
                raise AssertionError("journey contains failed checks even if a caller caught their exception")
            result["status"] = "passed"
    except Exception as error:
        result["status"] = "failed"
        result["failure"] = {"type": type(error).__name__, "message": str(error),
                             "traceback": traceback.format_exc()}
    kinds = Counter(step["kind"] for step in rig.steps)
    result.update({
        "assertions": rig.assertions, "steps": rig.steps, "snapshots": rig.snapshots,
        "synthetic_meeting_inputs": rig.meeting_inputs,
        "counts": {"scripted_user_operations": kinds["user_operation"],
                   "verification_requests": kinds["verification"], "poll_requests": kinds["poll"],
                   "http_requests": sum("method" in step for step in rig.steps),
                   "app_restarts": kinds["restart"], "assertions_passed": sum(a["passed"] for a in rig.assertions),
                   "assertions_failed": sum(not a["passed"] for a in rig.assertions),
                   "http_checks_failed": sum(step.get("passed") is False for step in rig.steps)},
        "mock_model_calls_by_stage": dict(model.calls), "mock_outbound_requests": rig.outbound,
    })
    return result


def _source_manifest():
    paths = [Path(__file__), ROOT / "pyproject.toml", *sorted((ROOT / "src/meeting_agent").glob("*.py"))]
    return {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def run_journeys(case_names=None):
    names = list(CASES) if case_names is None else list(case_names)
    if not names or len(names) != len(set(names)) or set(names) - CASES.keys():
        raise ValueError("case_names must be a non-empty unique selection of documented cases")
    started = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
    manifest = _source_manifest()
    with TemporaryDirectory(prefix="meeting-product-journeys-") as temporary:
        cases = [run_case(name, Path(temporary) / name) for name in names]
    final_manifest = _source_manifest()
    counts = Counter(case["status"] for case in cases)
    return {
        "schema_version": 1, "artifact_type": "executed_offline_product_journeys",
        "evidence_labels": ["engineering", "scripted_user_proxy"],
        "started_at": started, "finished_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "provider": "FakeModel with explicit missing-owner/one-time-failure fixture variants",
        "network": "socket connections forbidden; Feishu HTTP uses MockTransport only",
        "fixture": FIXTURE, "limitations": LIMITATIONS,
        "metric_definitions": {
            "scripted_user_operations": "HTTP steps explicitly chosen by the script, including setup, negative probes and recovery; not an optimized UX path, browser clicks or human effort",
            "http_requests": "All local ASGI requests including verification and worker polling",
            "poll_requests": "Scheduler-dependent bounded worker polling; excluded from scripted user operations",
            "time": "Wall-clock timestamps identify execution; no measured human time or efficiency claims",
        },
        "counts": {"total": len(cases), "passed": counts["passed"], "failed": counts["failed"]},
        "source_manifest": manifest, "source_manifest_after": final_manifest,
        "source_changed_during_run": manifest != final_manifest, "cases": cases,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh JSON file; existing files are never overwritten")
    parser.add_argument("--case", action="append", choices=list(CASES), dest="cases")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("--output already exists; choose a fresh report path")
    report = run_journeys(args.cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"report": str(args.output.resolve()), **report["counts"]}, ensure_ascii=False))
    return 1 if report["counts"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
