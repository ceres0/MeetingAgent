"""Project continuity and audited task progress, separate from approved evidence.

The tasks/proposals tables remain immutable after execution. Product edits live
in an overlay so a changed owner or due date cannot be mistaken for a meeting
fact. All joins and entry points are scoped to the caller's workspace.
"""

import json
from datetime import UTC, date, datetime
from uuid import uuid4

PRODUCT_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
    name TEXT NOT NULL, description TEXT NOT NULL, created_by TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY(workspace_id, project_id)
);
CREATE TABLE IF NOT EXISTS project_members (
    workspace_id TEXT NOT NULL, project_id TEXT NOT NULL, member_id TEXT NOT NULL,
    name TEXT NOT NULL, email TEXT, feishu_open_id TEXT, created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, member_id),
    FOREIGN KEY(workspace_id, project_id) REFERENCES projects(workspace_id, project_id)
);
CREATE TABLE IF NOT EXISTS meeting_projects (
    workspace_id TEXT NOT NULL, project_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    attached_at TEXT NOT NULL, PRIMARY KEY(workspace_id, meeting_id),
    FOREIGN KEY(workspace_id, project_id) REFERENCES projects(workspace_id, project_id),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS task_progress (
    workspace_id TEXT NOT NULL, task_id TEXT NOT NULL, version INTEGER NOT NULL,
    current_json TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, task_id), FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS task_history (
    event_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, task_id TEXT NOT NULL,
    version INTEGER NOT NULL, actor_id TEXT NOT NULL, reason TEXT NOT NULL,
    patch_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL, input_hash TEXT NOT NULL,
    result_json TEXT, created_at TEXT NOT NULL,
    UNIQUE(workspace_id, task_id, version),
    UNIQUE(workspace_id, task_id, idempotency_key),
    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS project_decisions (
    workspace_id TEXT NOT NULL, project_id TEXT NOT NULL, decision_id TEXT NOT NULL,
    meeting_id TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','superseded')),
    supersedes_id TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, decision_id),
    FOREIGN KEY(workspace_id, project_id) REFERENCES projects(workspace_id, project_id),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS decision_events (
    event_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
    decision_id TEXT NOT NULL, event TEXT NOT NULL, actor_id TEXT NOT NULL,
    detail_json TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(workspace_id, decision_id) REFERENCES project_decisions(workspace_id, decision_id)
);
CREATE TABLE IF NOT EXISTS project_task_links (
    workspace_id TEXT NOT NULL, project_id TEXT NOT NULL, link_id TEXT NOT NULL,
    task_id TEXT NOT NULL, related_task_id TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(relation IN ('followup','duplicate')),
    reason TEXT NOT NULL, actor_id TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, link_id),
    UNIQUE(workspace_id, project_id, task_id, related_task_id, relation),
    FOREIGN KEY(workspace_id, project_id) REFERENCES projects(workspace_id, project_id),
    FOREIGN KEY(task_id) REFERENCES tasks(task_id),
    FOREIGN KEY(related_task_id) REFERENCES tasks(task_id)
);
CREATE INDEX IF NOT EXISTS product_project_meetings
    ON meeting_projects(workspace_id, project_id);
CREATE UNIQUE INDEX IF NOT EXISTS product_member_names
    ON project_members(workspace_id, project_id, name);
CREATE INDEX IF NOT EXISTS product_task_history
    ON task_history(workspace_id, task_id, version);
"""


def _helpers():
    # Imported lazily because Store composes this mixin during its own import.
    from meeting_agent.storage import Conflict, Forbidden, NotFound, _hash, _json, _now

    return Conflict, Forbidden, NotFound, _hash, _json, _now


def _text(value, field, *, limit=1000, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"{field} must be {'a' if empty else 'a non-empty'} string of at most {limit} characters")
    return value.strip()


class ProductStoreMixin:
    """Additive methods; requires Store's connection and task decoding helpers."""

    @staticmethod
    def _product_project(connection, workspace_id, project_id):
        row = connection.execute(
            "SELECT * FROM projects WHERE workspace_id=? AND project_id=?",
            (workspace_id, project_id),
        ).fetchone()
        if row is None:
            raise _helpers()[2]("project not found")
        return row

    @staticmethod
    def _product_task(connection, workspace_id, task_id):
        row = connection.execute(
            "SELECT * FROM tasks WHERE workspace_id=? AND task_id=?", (workspace_id, task_id),
        ).fetchone()
        if row is None:
            raise _helpers()[2]("task not found")
        return row

    def _product_project_result(self, connection, row):
        result = dict(row)
        scope = (row["workspace_id"], row["project_id"])
        result["members"] = [dict(member) for member in connection.execute(
            "SELECT * FROM project_members WHERE workspace_id=? AND project_id=? ORDER BY created_at,member_id",
            scope,
        )]
        result["meetings"] = [self._meeting_result(connection, meeting) for meeting in connection.execute(
            "SELECT m.* FROM meetings m JOIN meeting_projects p "
            "ON p.workspace_id=m.workspace_id AND p.meeting_id=m.meeting_id "
            "WHERE p.workspace_id=? AND p.project_id=? ORDER BY m.created_at DESC,m.meeting_id",
            scope,
        )]
        result["meeting_count"] = len(result["meetings"])
        return result

    def create_project(self, workspace_id, name, description="", actor_id="local-api"):
        _, _, _, _, _, now = _helpers()
        name = _text(name, "name", limit=200)
        description = _text(description, "description", limit=10000, empty=True)
        actor_id = _text(actor_id, "actor_id", limit=200)
        project_id = "p_" + uuid4().hex
        with self._connection(write=True) as connection:
            connection.execute("INSERT INTO projects VALUES(?,?,?,?,?,?)", (
                workspace_id, project_id, name, description, actor_id, now(),
            ))
            return self._product_project_result(
                connection, self._product_project(connection, workspace_id, project_id),
            )

    def list_projects(self, workspace_id):
        with self._connection() as connection:
            return [self._product_project_result(connection, row) for row in connection.execute(
                "SELECT * FROM projects WHERE workspace_id=? ORDER BY created_at DESC,project_id",
                (workspace_id,),
            )]

    def get_project(self, workspace_id, project_id):
        with self._connection() as connection:
            return self._product_project_result(
                connection, self._product_project(connection, workspace_id, project_id),
            )

    def add_project_member(self, workspace_id, project_id, name, email=None, feishu_open_id=None):
        name = _text(name, "name", limit=200)
        email = None if email is None else _text(email, "email", limit=320)
        feishu_open_id = None if feishu_open_id is None else _text(feishu_open_id, "feishu_open_id", limit=200)
        member_id = "pm_" + uuid4().hex
        with self._connection(write=True) as connection:
            self._product_project(connection, workspace_id, project_id)
            existing = connection.execute(
                "SELECT 1 FROM project_members WHERE workspace_id=? AND project_id=? AND name=?",
                (workspace_id, project_id, name),
            ).fetchone()
            if existing:
                raise _helpers()[0]("a member with this name already exists in the project", "duplicate_member_name")
            connection.execute("INSERT INTO project_members VALUES(?,?,?,?,?,?,?)", (
                workspace_id, project_id, member_id, name, email, feishu_open_id, _helpers()[5](),
            ))
            return dict(connection.execute(
                "SELECT * FROM project_members WHERE workspace_id=? AND member_id=?",
                (workspace_id, member_id),
            ).fetchone())

    def update_project_member(self, workspace_id, project_id, member_id, patch):
        """Edit directory/contact mapping without changing any approved task owner."""
        if not isinstance(patch, dict) or not patch or set(patch) - {"name", "email", "feishu_open_id"}:
            raise ValueError("patch must contain name, email, or feishu_open_id")
        values = dict(patch)
        if "name" in values:
            values["name"] = _text(values["name"], "name", limit=200)
        for field, limit in (("email", 320), ("feishu_open_id", 200)):
            if field in values and values[field] is not None:
                values[field] = _text(values[field], field, limit=limit)
        with self._connection(write=True) as connection:
            self._product_project(connection, workspace_id, project_id)
            scope = (workspace_id, project_id, member_id)
            member = connection.execute(
                "SELECT * FROM project_members WHERE workspace_id=? AND project_id=? AND member_id=?",
                scope,
            ).fetchone()
            if member is None:
                raise _helpers()[2]("project member not found")
            if "name" in values and connection.execute(
                "SELECT 1 FROM project_members WHERE workspace_id=? AND project_id=? AND name=? AND member_id<>?",
                (workspace_id, project_id, values["name"], member_id),
            ).fetchone():
                raise _helpers()[0]("a member with this name already exists in the project", "duplicate_member_name")
            updated = {**dict(member), **values}
            connection.execute(
                "UPDATE project_members SET name=?,email=?,feishu_open_id=? "
                "WHERE workspace_id=? AND project_id=? AND member_id=?",
                (updated["name"], updated["email"], updated["feishu_open_id"], *scope),
            )
            return updated

    def attach_meeting(self, workspace_id, project_id, meeting_id):
        with self._connection(write=True) as connection:
            project = self._product_project(connection, workspace_id, project_id)
            self._require(connection, "meetings", workspace_id, meeting_id)
            existing = connection.execute(
                "SELECT project_id FROM meeting_projects WHERE workspace_id=? AND meeting_id=?",
                (workspace_id, meeting_id),
            ).fetchone()
            if existing is not None and existing["project_id"] != project_id:
                raise _helpers()[0]("meeting already belongs to another project", "meeting_project_conflict")
            connection.execute("INSERT OR IGNORE INTO meeting_projects VALUES(?,?,?,?)", (
                workspace_id, project_id, meeting_id, _helpers()[5](),
            ))
            return self._product_project_result(connection, project)

    @staticmethod
    def _task_history_result(row):
        result = {key: value for key, value in dict(row).items()
                  if key not in {"input_hash", "result_json"}}
        for field in ("patch", "before", "after"):
            result[field] = json.loads(result.pop(field + "_json"))
        return result

    def _product_task_result(self, connection, row):
        approved = self._task_result(connection, row)
        workspace_id, task_id = row["workspace_id"], row["task_id"]
        resolution = approved.get("condition_status", "unknown")
        unresolved = bool(approved.get("condition")) and resolution not in {"fulfilled", "waived_by_human"}
        # Legacy blocked_condition rows remain blocked even if metadata is absent.
        unresolved = unresolved or approved["status"] == "blocked_condition"
        current = {
            "title": approved["title"], "owner": approved["owner"],
            "due_date": approved["due_date"],
            "status": "blocked" if unresolved else approved["status"],
            "blocked_reason": approved.get("condition") if unresolved else None,
            "condition_resolution": resolution if resolution in {"fulfilled", "waived_by_human"} else None,
            "condition_unresolved": unresolved,
        }
        overlay = connection.execute(
            "SELECT * FROM task_progress WHERE workspace_id=? AND task_id=?", (workspace_id, task_id),
        ).fetchone()
        if overlay:
            current.update(json.loads(overlay["current_json"]))
        result = {**approved, **current, "approved": approved, "current": current,
                  "version": overlay["version"] if overlay else 1,
                  "updated_at": overlay["updated_at"] if overlay else approved["created_at"]}
        meeting = connection.execute(
            "SELECT r.meeting_id,m.title AS meeting_title,p.project_id FROM runs r "
            "JOIN meetings m ON m.workspace_id=r.workspace_id AND m.meeting_id=r.meeting_id "
            "LEFT JOIN meeting_projects p ON p.workspace_id=r.workspace_id AND p.meeting_id=r.meeting_id "
            "WHERE r.workspace_id=? AND r.run_id=?", (workspace_id, row["run_id"]),
        ).fetchone()
        if meeting:
            result.update(dict(meeting))
        result["history"] = [self._task_history_result(event) for event in connection.execute(
            "SELECT * FROM task_history WHERE workspace_id=? AND task_id=? ORDER BY version",
            (workspace_id, task_id),
        )]
        return result

    def _list_product_tasks(self, connection, workspace_id, project_id=None, meeting_id=None):
        if project_id is not None:
            self._product_project(connection, workspace_id, project_id)
        if meeting_id is not None:
            self._require(connection, "meetings", workspace_id, meeting_id)
        query = (
            "SELECT t.* FROM tasks t JOIN runs r ON r.workspace_id=t.workspace_id AND r.run_id=t.run_id "
            "LEFT JOIN meeting_projects p ON p.workspace_id=r.workspace_id AND p.meeting_id=r.meeting_id "
            "WHERE t.workspace_id=?"
        )
        params = [workspace_id]
        if project_id is not None:
            query += " AND p.project_id=?"
            params.append(project_id)
        if meeting_id is not None:
            query += " AND r.meeting_id=?"
            params.append(meeting_id)
        query += " ORDER BY t.created_at,t.task_id"
        return [self._product_task_result(connection, row) for row in connection.execute(query, params)]

    def list_product_tasks(self, workspace_id, project_id=None, meeting_id=None):
        with self._connection() as connection:
            return self._list_product_tasks(connection, workspace_id, project_id, meeting_id)

    def get_product_task(self, workspace_id, task_id):
        with self._connection() as connection:
            return self._product_task_result(
                connection, self._product_task(connection, workspace_id, task_id),
            )

    def update_task_progress(self, workspace_id, task_id, base_version, patch, reason,
                             actor_id="local-api", idempotency_key=None):
        conflict, forbidden, _, digest, serialize, now = _helpers()
        reason = _text(reason, "reason", limit=4000)
        actor_id = _text(actor_id, "actor_id", limit=200)
        if not isinstance(base_version, int) or isinstance(base_version, bool) or base_version < 1:
            raise ValueError("base_version must be a positive integer")
        allowed = {"title", "owner", "due_date", "status", "blocked_reason", "condition_resolution"}
        if not isinstance(patch, dict) or not patch or set(patch) - allowed:
            raise ValueError("patch must contain supported task fields")
        patch = dict(patch)
        for field in ("title", "owner"):
            if field in patch:
                patch[field] = _text(patch[field], field, limit=1000 if field == "title" else 200)
        if "due_date" in patch and patch["due_date"] is not None:
            if not isinstance(patch["due_date"], str):
                raise ValueError("due_date must be an ISO date or null")
            try:
                parsed = date.fromisoformat(patch["due_date"])
            except ValueError as error:
                raise ValueError("due_date must be an ISO date or null") from error
            if parsed.isoformat() != patch["due_date"]:
                raise ValueError("due_date must use YYYY-MM-DD")
        if "status" in patch and (not isinstance(patch["status"], str) or patch["status"] not in {
            "open", "in_progress", "blocked", "completed", "cancelled",
        }):
            raise ValueError("unsupported task status")
        if "blocked_reason" in patch and patch["blocked_reason"] is not None:
            patch["blocked_reason"] = _text(patch["blocked_reason"], "blocked_reason", limit=4000)
        if "condition_resolution" in patch and (
            not isinstance(patch["condition_resolution"], str)
            or patch["condition_resolution"] not in {"fulfilled", "waived_by_human"}
        ):
            raise ValueError("condition_resolution must be fulfilled or waived_by_human")
        key = uuid4().hex if idempotency_key is None else _text(idempotency_key, "idempotency_key", limit=200)
        input_hash = digest({"base_version": base_version, "patch": patch, "reason": reason, "actor_id": actor_id})
        with self._connection(write=True) as connection:
            row = self._product_task(connection, workspace_id, task_id)
            replay = connection.execute(
                "SELECT * FROM task_history WHERE workspace_id=? AND task_id=? AND idempotency_key=?",
                (workspace_id, task_id, key),
            ).fetchone()
            if replay:
                if replay["input_hash"] != input_hash:
                    raise conflict("idempotency key belongs to a different task update", "idempotency_conflict")
                return json.loads(replay["result_json"])
            before = self._product_task_result(connection, row)
            if before["version"] != base_version:
                raise conflict("task changed; reload before saving", "stale_task_version")
            current = {**before["current"], **patch}
            if "condition_resolution" in patch:
                if not before["condition_unresolved"]:
                    raise conflict("task has no unresolved condition", "condition_already_resolved")
                current["condition_unresolved"] = False
                if "status" not in patch:
                    current["status"] = "open"
                if "blocked_reason" not in patch:
                    current["blocked_reason"] = None
            if current["condition_unresolved"]:
                if current["status"] != "blocked":
                    raise forbidden("resolve the task condition explicitly before changing status", "condition_unresolved")
                # A normal edit cannot erase the reason the approved action is blocked.
                current["blocked_reason"] = before["approved"].get("condition") or before["blocked_reason"] or "待确认执行条件"
            if current["status"] == "blocked" and not current["blocked_reason"]:
                raise ValueError("blocked tasks require blocked_reason")
            if current["status"] != "blocked":
                current["blocked_reason"] = None
            timestamp = now()
            next_version = base_version + 1
            connection.execute(
                "INSERT INTO task_progress VALUES(?,?,?,?,?) ON CONFLICT(workspace_id,task_id) DO UPDATE "
                "SET version=excluded.version,current_json=excluded.current_json,updated_at=excluded.updated_at",
                (workspace_id, task_id, next_version, serialize(current), timestamp),
            )
            event_id = "th_" + uuid4().hex
            connection.execute("INSERT INTO task_history VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                event_id, workspace_id, task_id, next_version, actor_id, reason,
                serialize(patch), serialize(before["current"]), serialize(current),
                key, input_hash, None, timestamp,
            ))
            result = self._product_task_result(connection, row)
            connection.execute("UPDATE task_history SET result_json=? WHERE event_id=?", (
                serialize(result), event_id,
            ))
            return result

    def _require_project_meeting(self, connection, workspace_id, project_id, meeting_id):
        self._product_project(connection, workspace_id, project_id)
        self._require(connection, "meetings", workspace_id, meeting_id)
        if connection.execute(
            "SELECT 1 FROM meeting_projects WHERE workspace_id=? AND project_id=? AND meeting_id=?",
            (workspace_id, project_id, meeting_id),
        ).fetchone() is None:
            raise _helpers()[0]("meeting does not belong to this project", "meeting_project_conflict")

    def record_decision(self, workspace_id, project_id, meeting_id, title, detail,
                        actor_id="local-api", supersedes_id=None):
        conflict, _, not_found, _, serialize, now = _helpers()
        title = _text(title, "title", limit=1000)
        detail = _text(detail, "detail", limit=10000, empty=True)
        actor_id = _text(actor_id, "actor_id", limit=200)
        decision_id, timestamp = "d_" + uuid4().hex, now()
        with self._connection(write=True) as connection:
            self._require_project_meeting(connection, workspace_id, project_id, meeting_id)
            if supersedes_id is not None:
                previous = connection.execute(
                    "SELECT * FROM project_decisions WHERE workspace_id=? AND project_id=? AND decision_id=?",
                    (workspace_id, project_id, supersedes_id),
                ).fetchone()
                if previous is None:
                    raise not_found("prior project decision not found")
                if previous["status"] != "active":
                    raise conflict("prior decision was already superseded", "decision_superseded")
                connection.execute(
                    "UPDATE project_decisions SET status='superseded' WHERE workspace_id=? AND decision_id=?",
                    (workspace_id, supersedes_id),
                )
            connection.execute("INSERT INTO project_decisions VALUES(?,?,?,?,?,?,?,?,?,?)", (
                workspace_id, project_id, decision_id, meeting_id, title, detail,
                "active", supersedes_id, actor_id, timestamp,
            ))
            connection.execute("INSERT INTO decision_events VALUES(?,?,?,?,?,?,?,?)", (
                "de_" + uuid4().hex, workspace_id, project_id, decision_id,
                "decision_replaced" if supersedes_id else "decision_recorded", actor_id,
                serialize({"title": title, "detail": detail, "meeting_id": meeting_id,
                           "supersedes_id": supersedes_id, "origin": "human_recorded"}), timestamp,
            ))
            return dict(connection.execute(
                "SELECT * FROM project_decisions WHERE workspace_id=? AND decision_id=?",
                (workspace_id, decision_id),
            ).fetchone())

    def link_project_tasks(self, workspace_id, project_id, task_id, related_task_id,
                           relation, reason, actor_id="local-api"):
        reason = _text(reason, "reason", limit=4000)
        actor_id = _text(actor_id, "actor_id", limit=200)
        if not isinstance(relation, str) or relation not in {"followup", "duplicate"}:
            raise ValueError("relation must be followup or duplicate")
        if task_id == related_task_id:
            raise ValueError("a task cannot be linked to itself")
        with self._connection(write=True) as connection:
            self._product_project(connection, workspace_id, project_id)
            for target in (task_id, related_task_id):
                task = self._product_task_result(connection, self._product_task(connection, workspace_id, target))
                if task.get("project_id") != project_id:
                    raise _helpers()[0]("both tasks must belong to this project", "task_project_conflict")
            scope = (workspace_id, project_id, task_id, related_task_id, relation)
            existing = connection.execute(
                "SELECT * FROM project_task_links WHERE workspace_id=? AND project_id=? "
                "AND task_id=? AND related_task_id=? AND relation=?", scope,
            ).fetchone()
            if existing:
                return dict(existing)
            link_id = "tl_" + uuid4().hex
            connection.execute("INSERT INTO project_task_links VALUES(?,?,?,?,?,?,?,?,?)", (
                workspace_id, project_id, link_id, task_id, related_task_id, relation,
                reason, actor_id, _helpers()[5](),
            ))
            return dict(connection.execute(
                "SELECT * FROM project_task_links WHERE workspace_id=? AND link_id=?", (workspace_id, link_id),
            ).fetchone())

    def project_agenda(self, workspace_id, project_id, today=None):
        if today is None:
            today = datetime.now(UTC).date()
        elif isinstance(today, str):
            today = date.fromisoformat(today)
        if not isinstance(today, date) or isinstance(today, datetime):
            raise ValueError("today must be an ISO date")
        with self._connection() as connection:
            project = self._product_project_result(
                connection, self._product_project(connection, workspace_id, project_id),
            )
            tasks = self._list_product_tasks(connection, workspace_id, project_id)
            unfinished = [task for task in tasks if task["status"] not in {"completed", "cancelled"}]
            overdue = []
            for task in unfinished:
                try:
                    due = date.fromisoformat(task["due_date"] or "")
                except (ValueError, TypeError):
                    continue  # Relative/unknown legacy dates are never guessed.
                if due < today:
                    overdue.append(task)
            scope = (workspace_id, project_id)
            decisions = [dict(row) for row in connection.execute(
                "SELECT * FROM project_decisions WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC,decision_id",
                scope,
            )]
            events = []
            for row in connection.execute(
                "SELECT * FROM decision_events WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC,event_id",
                scope,
            ):
                event = dict(row)
                event["detail"] = json.loads(event.pop("detail_json"))
                events.append(event)
            return {
                "project": project, "as_of": today.isoformat(),
                "unfinished_tasks": unfinished,
                "blocked_tasks": [task for task in unfinished if task["status"] == "blocked"],
                "overdue_tasks": overdue, "decisions": decisions, "decision_changes": events,
                "recent_meetings": project["meetings"][:10],
                "task_links": [dict(row) for row in connection.execute(
                    "SELECT * FROM project_task_links WHERE workspace_id=? AND project_id=? ORDER BY created_at,link_id",
                    scope,
                )],
                "suggested_topics": ([{"kind": "blocked_task", "task_id": task["task_id"],
                                       "title": task["title"], "reason": task["blocked_reason"]}
                                      for task in unfinished if task["status"] == "blocked"]
                                     + [{"kind": "overdue_task", "task_id": task["task_id"],
                                         "title": task["title"], "due_date": task["due_date"]}
                                        for task in overdue if task["status"] != "blocked"]
                                     + [{"kind": "progress_check", "task_id": task["task_id"],
                                         "title": task["title"], "reason": "核对上次会议行动的进展", "due_date": task["due_date"]}
                                        for task in unfinished if task["status"] != "blocked" and task not in overdue]
                                     + [{"kind": "decision_change", "decision_id": item["decision_id"],
                                         "title": item["title"], "reason": "确认最新决定及其替代的原决定"}
                                        for item in decisions if item.get("supersedes_id") and item["status"] != "superseded"]),
            }
