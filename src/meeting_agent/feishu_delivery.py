"""Explicit, durable delivery of confirmed local tasks to Feishu Tasks v2.

The server owns credentials and the destination. A preview hash binds confirmation
to the exact outbound payload. Feishu's client_token is only idempotent for five
minutes after success, so an uncertain POST is never blindly retried, even after
a restart. A GET with an independently obtained task GUID can reconcile it.

References (checked 2026-10-08):
https://open.feishu.cn/document/task-v2/overview
https://open.feishu.cn/document/task-v2/task/create
https://open.feishu.cn/document/task-v2/task/patch
https://open.feishu.cn/document/server-docs/authentication-management/access-token/tenant_access_token_internal
https://github.com/larksuite/oapi-sdk-go/blob/v3_main/service/task/v2/model.go
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from threading import Lock
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from dotenv import dotenv_values

from meeting_agent.storage import Conflict, Forbidden, NotFound, _hash, _json, _now

FEISHU_API = "https://open.feishu.cn/open-apis"
DELIVERIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS feishu_deliveries (
 workspace_id TEXT NOT NULL, task_id TEXT NOT NULL, delivery_id TEXT NOT NULL UNIQUE,
 task_version INTEGER NOT NULL, payload_hash TEXT NOT NULL, payload TEXT NOT NULL,
 app_id TEXT NOT NULL, status TEXT NOT NULL,
 actor_id TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
 remote_task_guid TEXT, remote_url TEXT, error_code TEXT, error_message TEXT,
 supersedes_delivery_id TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,task_id),
 FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS feishu_delivery_events (
 event_id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL,
 task_id TEXT NOT NULL, event TEXT NOT NULL, actor_id TEXT,
 detail TEXT NOT NULL, created_at TEXT NOT NULL,
 FOREIGN KEY(workspace_id,task_id) REFERENCES feishu_deliveries(workspace_id,task_id)
);
"""


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str = field(default="", repr=False)
    app_secret: str = field(default="", repr=False)
    tasklist_guid: str = ""
    public_base_url: str = ""

    @classmethod
    def from_env(cls, environ=None, *, env_file=".env"):
        # Explicit mappings make tests independent of the developer's secrets.
        # As with Settings, the process environment overrides the local .env.
        env = ({**dotenv_values(env_file), **os.environ} if environ is None else environ)
        return cls(*((env.get(key) or "").strip() for key in (
            "FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_TASKLIST_GUID",
            "MEETING_AGENT_PUBLIC_BASE_URL",
        )))

    def missing(self) -> list[str]:
        return [key for key, value in (
            ("FEISHU_APP_ID", self.app_id), ("FEISHU_APP_SECRET", self.app_secret),
            ("FEISHU_TASKLIST_GUID", self.tasklist_guid),
        ) if not value]


class _ProviderFailure(Exception):
    """Only fixed, safe messages are retained; provider bodies may echo secrets."""

    def __init__(self, code: str, message: str, *, uncertain: bool = False):
        super().__init__(message)
        self.code, self.uncertain = code, uncertain


def _calendar_due(value: str | None, timezone: str | None) -> dict | None:
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            day = date.fromisoformat(value)
            # All-day dates are calendar dates, represented at UTC midnight.
            moment = datetime(day.year, day.month, day.day, tzinfo=UTC)
            return {"timestamp": str(int(moment.timestamp() * 1000)), "is_all_day": True}
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
            raise ValueError("explicit ISO date or datetime required")
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            if not timezone:
                raise ValueError("timezone required")
            zone = ZoneInfo(timezone)
            first = moment.replace(tzinfo=zone, fold=0)
            second = moment.replace(tzinfo=zone, fold=1)
            if first.utcoffset() != second.utcoffset():
                raise ValueError("ambiguous or nonexistent local time")
            moment = first
        return {"timestamp": str(int(moment.timestamp() * 1000)), "is_all_day": False}
    except (ValueError, TypeError, ZoneInfoNotFoundError) as exc:
        raise Conflict("截止日期需要明确的日期，或带时区的时间。", "feishu_due_invalid") from exc


def _safe_remote_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if (parsed.scheme == "https" and parsed.hostname
            and (parsed.hostname == "feishu.cn" or parsed.hostname.endswith(".feishu.cn"))
            and not parsed.username and not parsed.password):
        return value
    return None


class FeishuDeliveryService:
    def __init__(self, store, config: FeishuConfig | None = None,
                 *, client: httpx.Client | None = None):
        self.store = store
        self.config = config if config is not None else FeishuConfig.from_env()
        self._client = client or httpx.Client(timeout=20, follow_redirects=False)
        self._owns_client = client is None
        self._token = ""
        self._token_expires = 0.0
        self._token_lock = Lock()
        with store._connection() as connection:
            connection.executescript(DELIVERIES_SCHEMA)
        with store._connection(write=True) as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(feishu_deliveries)")}
            if "supersedes_delivery_id" not in columns:
                connection.execute("ALTER TABLE feishu_deliveries ADD COLUMN supersedes_delivery_id TEXT")

    def close(self):
        if self._owns_client:
            self._client.close()

    def status(self) -> dict:
        missing = self.config.missing()
        return {"provider": "feishu", "configured": not missing, "missing": missing,
                "mode": "explicit_confirmation", "sync_mode": "create_only",
                "uncertain_retry": "reconcile_only"}

    def _configured(self):
        if self.config.missing():
            raise Conflict("请先在服务端配置飞书应用与目标任务清单。", "feishu_not_configured")
        try:
            UUID(self.config.tasklist_guid)
        except (ValueError, TypeError) as exc:
            raise Conflict("服务端飞书任务清单 GUID 配置无效。", "feishu_config_invalid") from exc

    def _task(self, workspace_id, task_id, connection=None):
        if connection is not None:
            return self.store._product_task_result(connection, self.store._product_task(
                connection, workspace_id, task_id,
            ))
        return self.store.get_product_task(workspace_id, task_id)

    def _payload(self, workspace_id: str, task: dict, connection=None) -> dict:
        self._configured()
        current = task.get("current", task)
        status = current.get("status", task.get("status"))
        if status not in {"open", "in_progress", "todo"}:
            raise Forbidden("只有已确认且未阻塞、未完成的任务可以交付。", "feishu_task_ineligible")
        if task.get("condition_unresolved", current.get("condition_unresolved", True)):
            raise Forbidden("请先确认任务的前置条件已满足。", "feishu_condition_unresolved")
        owner = current.get("owner", task.get("owner"))
        project_id = task.get("project_id")
        if not project_id:
            raise Conflict("请先把会议归入项目，并配置负责人的飞书身份。", "feishu_member_mapping_required")
        project = (self.store.get_project(workspace_id, project_id) if connection is None
                   else self.store._product_project_result(connection, self.store._product_project(
                       connection, workspace_id, project_id,
                   )))
        matches = [member for member in project.get("members", [])
                   if member.get("name") == owner and member.get("feishu_open_id")]
        if len(matches) != 1 or not re.fullmatch(r"ou_[A-Za-z0-9]+", matches[0]["feishu_open_id"]):
            raise Conflict("负责人需要唯一、明确的飞书 open_id 映射。", "feishu_member_mapping_required")
        meeting = (self.store.get_meeting(workspace_id, task["meeting_id"]) if connection is None
                   else self.store._meeting_result(connection, self.store._require(
                       connection, "meetings", workspace_id, task["meeting_id"],
                   )))
        title = current.get("title", task.get("title", "")).strip()
        if not title or len(title) > 3000:
            raise Conflict("任务标题为空或超过飞书的 3000 字符上限。", "feishu_title_invalid")
        version = task["version"]
        description = [f"来源会议：{meeting['title']}", f"本地任务：{task['task_id']}（版本 {version}）"]
        if self.config.public_base_url:
            base = urlsplit(self.config.public_base_url)
            if (base.scheme not in {"http", "https"} or not base.netloc
                    or base.username or base.password or base.query or base.fragment):
                raise Conflict("服务端会议链接配置无效。", "feishu_config_invalid")
            description.append(f"会议链接：{self.config.public_base_url.rstrip('/')}"
                               f"/#/meetings/{quote(task['meeting_id'], safe='')}")
        citations = task.get("citations", [])
        quotes = list(dict.fromkeys(citation.get("quote", "").strip()
                                   for citation in citations if citation.get("quote")))
        if quotes:
            description.extend(["原文依据：", *quotes])
        if task.get("condition"):
            description.append(f"前置条件（已确认）：{task['condition']}")
        text = "\n".join(description)
        if len(text) > 3000:
            text = text[:2960] + "\n（原文节选，完整依据请在会议工作台查看）"
        payload = {
            "summary": title, "description": text,
            "members": [{"id": matches[0]["feishu_open_id"], "type": "user", "role": "assignee"}],
            "tasklists": [{"tasklist_guid": self.config.tasklist_guid}],
        }
        due = _calendar_due(current.get("due_date", task.get("due_date")),
                            meeting.get("meeting_timezone"))
        if due:
            payload["due"] = due
        # A correction after a proven rejection has a fresh provider token even
        # if only the project member mapping changed, without a task version bump.
        marker = _hash({"workspace_id": workspace_id, "task_id": task["task_id"],
                        "version": version, "proposal_hash": task.get("proposal_hash"),
                        "app_id": self.config.app_id, "payload": payload})
        payload["extra"] = _json({"meeting_agent_delivery": marker})
        payload["client_token"] = uuid5(NAMESPACE_URL, f"meeting-agent:{marker}").hex
        return payload

    @staticmethod
    def _receipt(row) -> dict:
        result = dict(row)
        # App identity and the internal idempotency token stay server-side.
        result.pop("app_id", None)
        payload = json.loads(result.pop("payload"))
        result["summary"] = payload["summary"]
        result["tasklist_guid"] = payload["tasklists"][0]["tasklist_guid"]
        if result["status"] == "sending":
            age = (datetime.now(UTC) - datetime.fromisoformat(result["updated_at"])).total_seconds()
            if age > 90:
                result["status"] = "unknown"
                result["error_code"] = "feishu_interrupted"
                result["error_message"] = "交付中断，结果未知；请在飞书查找任务并核对回执。"
        result["can_retry"] = result["status"] == "failed"
        result["needs_reconciliation"] = result["status"] == "unknown"
        return result

    def get_delivery(self, workspace_id: str, task_id: str) -> dict | None:
        self._task(workspace_id, task_id)
        with self.store._connection() as connection:
            row = connection.execute("SELECT * FROM feishu_deliveries WHERE workspace_id=? AND task_id=?",
                                     (workspace_id, task_id)).fetchone()
        return None if row is None else self._receipt(row)

    def list_deliveries(self, workspace_id: str) -> list[dict]:
        with self.store._connection() as connection:
            return [self._receipt(row) for row in connection.execute(
                "SELECT * FROM feishu_deliveries WHERE workspace_id=? ORDER BY created_at DESC",
                (workspace_id,),
            )]

    def list_events(self, workspace_id: str, task_id: str) -> list[dict]:
        self._task(workspace_id, task_id)
        with self.store._connection() as connection:
            events = []
            for row in connection.execute(
                    "SELECT * FROM feishu_delivery_events WHERE workspace_id=? AND task_id=? ORDER BY event_id",
                    (workspace_id, task_id)):
                event = dict(row)
                event["detail"] = json.loads(event["detail"])
                events.append(event)
            return events

    @staticmethod
    def _event(connection, workspace_id, task_id, event, actor_id, detail):
        connection.execute("""INSERT INTO feishu_delivery_events
            (workspace_id,task_id,event,actor_id,detail,created_at) VALUES(?,?,?,?,?,?)""",
            (workspace_id, task_id, event, actor_id, _json(detail), _now()))

    def preview(self, workspace_id: str, task_id: str) -> dict:
        task = self._task(workspace_id, task_id)
        payload = self._payload(workspace_id, task)
        delivery = self.get_delivery(workspace_id, task_id)
        supersedes = (delivery["delivery_id"] if delivery and delivery["status"] == "failed"
                      and delivery["payload_hash"] != _hash(payload) else None)
        return {"provider": "feishu", "task_id": task_id, "task_version": task["version"],
                "payload_hash": _hash(payload), "payload": payload,
                "owner": task.get("current", task).get("owner", task.get("owner")),
                "due_date": task.get("current", task).get("due_date", task.get("due_date")),
                "delivery": delivery, "sync_mode": "create_only",
                "supersedes_delivery_id": supersedes}

    def _request(self, method, path, *, json_body=None, token=None, creation=False):
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = self._client.request(method, f"{FEISHU_API}{path}",
                                            headers=headers, json=json_body,
                                            timeout=20, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise _ProviderFailure("feishu_network_error", "飞书请求未获得有效响应。",
                                   uncertain=creation) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise _ProviderFailure("feishu_invalid_response", "飞书返回了无法验证的响应。",
                                   uncertain=creation) from exc
        code = data.get("code") if isinstance(data, dict) else None
        if not 200 <= response.status_code < 300 or code != 0:
            # Only explicit validation/auth/permission/rate-limit rejections are
            # known non-effects. Internal errors and unfamiliar codes reconcile.
            known_rejection = code in {
                1470400, 1470403, 1470404, 1470429,
                99991400, 99991401, 99991661, 99991663, 99991664, 99991665,
                99991668, 99991671, 99991672,
            } and response.status_code < 500
            safe_code = str(code) if isinstance(code, int) else "invalid"
            raise _ProviderFailure(f"feishu_api_{safe_code}",
                                   f"飞书请求未成功（HTTP {response.status_code}，业务码 {safe_code}）。",
                                   uncertain=creation and not known_rejection)
        return data

    def _access_token(self) -> str:
        with self._token_lock:
            if self._token and time.monotonic() < self._token_expires:
                return self._token
            data = self._request("POST", "/auth/v3/tenant_access_token/internal", json_body={
                "app_id": self.config.app_id, "app_secret": self.config.app_secret,
            })
            token, expire = data.get("tenant_access_token"), data.get("expire")
            if not isinstance(token, str) or not token or not isinstance(expire, int) or expire <= 0:
                raise _ProviderFailure("feishu_auth_invalid", "飞书未返回有效的应用凭证。")
            self._token = token
            self._token_expires = time.monotonic() + max(0, expire - 120)
            return token

    def deliver(self, workspace_id: str, task_id: str, expected_version: int,
                actor_id: str, expected_payload_hash: str) -> dict:
        if not actor_id.strip():
            raise Forbidden("交付需要明确的操作者。", "actor_required")
        with self.store._connection(write=True) as connection:
            task = self._task(workspace_id, task_id, connection)
            row = connection.execute("SELECT * FROM feishu_deliveries WHERE workspace_id=? AND task_id=?",
                                     (workspace_id, task_id)).fetchone()
            if row and row["status"] in {"succeeded", "sending", "unknown"}:
                return self._receipt(row)
            if task["version"] != expected_version:
                raise Conflict("任务已变更，请重新预览后确认。", "task_version_conflict")
            payload = self._payload(workspace_id, task, connection)
            digest = _hash(payload)
            if digest != expected_payload_hash:
                raise Conflict("交付内容或负责人映射已变更，请重新预览。", "feishu_preview_conflict")
            changed = row and (row["payload_hash"] != digest or row["app_id"] != self.config.app_id)
            if changed and row["status"] != "failed":
                raise Conflict("已冻结的交付内容发生变化，需要人工处理旧交付记录。", "feishu_delivery_conflict")
            now = _now()
            if row is None:
                connection.execute("""INSERT INTO feishu_deliveries
                    (workspace_id,task_id,delivery_id,task_version,payload_hash,payload,app_id,
                    status,actor_id,attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (workspace_id, task_id, f"fd_{payload['client_token']}", expected_version, digest,
                     _json(payload), self.config.app_id, "pending", actor_id, 0, now, now))
            elif changed:
                # Only an explicit non-effect result can be superseded. The
                # fresh preview hash above is the user's approval of this exact
                # correction; old receipt and payload stay in append-only audit.
                replacement_id = f"fd_{payload['client_token']}"
                self._event(connection, workspace_id, task_id, "failed_delivery_superseded", actor_id,
                            {"previous_receipt": self._receipt(row),
                             "previous_payload": json.loads(row["payload"]),
                             "replacement_delivery_id": replacement_id,
                             "replacement_payload_hash": digest,
                             "replacement_task_version": expected_version})
                connection.execute("""UPDATE feishu_deliveries SET delivery_id=?,task_version=?,
                    payload_hash=?,payload=?,app_id=?,status='pending',actor_id=?,attempts=0,
                    remote_task_guid=NULL,remote_url=NULL,error_code=NULL,error_message=NULL,
                    supersedes_delivery_id=?,created_at=?,updated_at=?
                    WHERE workspace_id=? AND task_id=? AND status='failed'""",
                    (replacement_id, expected_version, digest, _json(payload), self.config.app_id,
                     actor_id, row["delivery_id"], now, now, workspace_id, task_id))
            connection.execute("""UPDATE feishu_deliveries SET status='sending',attempts=attempts+1,
                updated_at=?,error_code=NULL,error_message=NULL WHERE workspace_id=? AND task_id=?""",
                (now, workspace_id, task_id))
            self._event(connection, workspace_id, task_id, "delivery_started", actor_id,
                        {"task_version": expected_version, "payload_hash": digest})
        try:
            token = self._access_token()
            response = self._request("POST", "/task/v2/tasks?user_id_type=open_id",
                                     json_body=payload, token=token, creation=True)
            remote = self._response_task(response)
            guid = self._remote_guid(remote)
            return self._finish(workspace_id, task_id, "succeeded", remote_task_guid=guid,
                                remote_url=_safe_remote_url(remote.get("url")))
        except _ProviderFailure as exc:
            # Never retain provider response bodies, tokens, or request secrets.
            if exc.code.startswith("feishu_api_999916"):
                self._token, self._token_expires = "", 0.0
            return self._finish(workspace_id, task_id, "unknown" if exc.uncertain else "failed",
                                error_code=exc.code, error_message=str(exc))

    @staticmethod
    def _response_task(response):
        data = response.get("data")
        remote = data.get("task") if isinstance(data, dict) else None
        if not isinstance(remote, dict):
            raise _ProviderFailure("feishu_receipt_invalid", "飞书回执缺少有效任务，请核对交付结果。",
                                   uncertain=True)
        return remote

    @staticmethod
    def _remote_guid(remote):
        try:
            if not isinstance(remote.get("guid"), str):
                raise ValueError("GUID must be a string")
            return str(UUID(remote["guid"]))
        except (ValueError, TypeError, KeyError) as exc:
            raise _ProviderFailure("feishu_receipt_invalid", "飞书回执缺少有效任务 GUID，请核对交付结果。",
                                   uncertain=True) from exc

    def _finish(self, workspace_id, task_id, status, *, remote_task_guid=None,
                remote_url=None, error_code=None, error_message=None, reconciled_by=None):
        with self.store._connection(write=True) as connection:
            previous = connection.execute(
                "SELECT * FROM feishu_deliveries WHERE workspace_id=? AND task_id=?",
                (workspace_id, task_id),
            ).fetchone()
            if previous["status"] == "succeeded":
                # Concurrent reconciliation cannot downgrade a verified receipt.
                return self._receipt(previous)
            connection.execute("""UPDATE feishu_deliveries SET status=?,remote_task_guid=?,remote_url=?,
                error_code=?,error_message=?,updated_at=? WHERE workspace_id=? AND task_id=?""",
                (status, remote_task_guid, remote_url, error_code, error_message, _now(), workspace_id, task_id))
            self._event(connection, workspace_id, task_id,
                        "delivery_reconciled" if reconciled_by else "delivery_result",
                        reconciled_by, {"status": status, "error_code": error_code,
                                        "remote_task_guid": remote_task_guid})
            row = connection.execute("SELECT * FROM feishu_deliveries WHERE workspace_id=? AND task_id=?",
                                     (workspace_id, task_id)).fetchone()
            return self._receipt(row)

    def reconcile(self, workspace_id: str, task_id: str, task_guid: str, actor_id: str) -> dict:
        """Read one user-supplied GUID; never search by a guessed title or create."""
        if not actor_id.strip():
            raise Forbidden("核对回执需要明确的操作者。", "actor_required")
        self._task(workspace_id, task_id)
        self._configured()
        try:
            guid = str(UUID(task_guid))
        except (ValueError, TypeError) as exc:
            raise Conflict("请提供飞书任务链接中的有效 GUID。", "feishu_guid_invalid") from exc
        with self.store._connection() as connection:
            row = connection.execute("SELECT * FROM feishu_deliveries WHERE workspace_id=? AND task_id=?",
                                     (workspace_id, task_id)).fetchone()
        if row is None:
            raise NotFound("delivery not found")
        receipt = self._receipt(row)
        if receipt["status"] == "succeeded":
            return receipt
        if receipt["status"] != "unknown":
            raise Conflict("只有结果未知的交付需要核对回执。", "feishu_reconcile_ineligible")
        if row["app_id"] != self.config.app_id:
            raise Conflict("请恢复原交付所用的飞书应用后核对。", "feishu_delivery_conflict")
        frozen = json.loads(row["payload"])
        try:
            response = self._request("GET", f"/task/v2/tasks/{guid}?user_id_type=open_id",
                                     token=self._access_token())
            remote = self._response_task(response)
            if self._remote_guid(remote) != guid or remote.get("extra") != frozen["extra"]:
                raise Conflict("该飞书任务与本地交付标识不匹配。", "feishu_receipt_mismatch")
            return self._finish(workspace_id, task_id, "succeeded", remote_task_guid=guid,
                                remote_url=_safe_remote_url(remote.get("url")), reconciled_by=actor_id)
        except _ProviderFailure as exc:
            return self._finish(workspace_id, task_id, "unknown", error_code=exc.code,
                                error_message="未能核对飞书回执；请检查任务 GUID 和应用权限后重试。")
