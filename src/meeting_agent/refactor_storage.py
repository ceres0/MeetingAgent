"""Additive reliability records used by Store's explicitly versioned run path.

Legacy business tables and hash values remain readable. New effects still use
Store's BEGIN IMMEDIATE transaction and the original tasks table; the extra
records bind source snapshots, budgets, revisions, and execution receipts.
"""

import json
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

from meeting_agent.schemas import Action

REFACTOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS meeting_context (
 workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, meeting_timezone TEXT,
 PRIMARY KEY(workspace_id,meeting_id),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
CREATE TABLE IF NOT EXISTS source_versions (
 workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, source_revision TEXT NOT NULL,
 snapshot TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,meeting_id,source_revision),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
CREATE TABLE IF NOT EXISTS legacy_run_sources (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, source_revision TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS refactor_runs (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, metadata TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS refactor_run_intents (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS run_budgets (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, kind TEXT NOT NULL,
 limit_value INTEGER NOT NULL CHECK(limit_value >= 0),
 used INTEGER NOT NULL DEFAULT 0 CHECK(used >= 0),
 PRIMARY KEY(workspace_id,run_id,kind),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS run_evidence_catalog (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, kind TEXT NOT NULL,
 entry_id TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id,kind,entry_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS run_operations (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, operation_key TEXT NOT NULL,
 input_fingerprint TEXT NOT NULL, kind TEXT NOT NULL, units INTEGER NOT NULL,
 status TEXT NOT NULL, result TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id,operation_key),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS scan_windows (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, window_id TEXT NOT NULL,
 specification TEXT NOT NULL, status TEXT NOT NULL, result TEXT, error TEXT,
 PRIMARY KEY(workspace_id,run_id,window_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS proposal_revisions (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, revision INTEGER NOT NULL,
 proposal_hash TEXT NOT NULL, snapshot TEXT NOT NULL, status TEXT NOT NULL,
 decision TEXT, approved_by TEXT, decided_at TEXT, expires_at TEXT,
 created_at TEXT NOT NULL, executed_at TEXT, execution_result TEXT,
 PRIMARY KEY(workspace_id,run_id,revision), UNIQUE(workspace_id,run_id,proposal_hash),
 FOREIGN KEY(workspace_id,run_id) REFERENCES proposals(workspace_id,run_id)
);
CREATE TABLE IF NOT EXISTS proposal_edit_requests (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
 input_hash TEXT NOT NULL, revision INTEGER NOT NULL,
 PRIMARY KEY(workspace_id,run_id,idempotency_key),
 FOREIGN KEY(workspace_id,run_id,revision) REFERENCES proposal_revisions(workspace_id,run_id,revision)
);
CREATE TABLE IF NOT EXISTS human_change_events (
 event_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
 revision INTEGER NOT NULL, actor_id TEXT NOT NULL, reason TEXT NOT NULL,
 changes TEXT NOT NULL, created_at TEXT NOT NULL,
 FOREIGN KEY(workspace_id,run_id,revision) REFERENCES proposal_revisions(workspace_id,run_id,revision)
);
CREATE TABLE IF NOT EXISTS task_metadata (
 task_id TEXT PRIMARY KEY, metadata TEXT NOT NULL,
 FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS source_task_links (
 workspace_id TEXT NOT NULL, source_action_id TEXT NOT NULL,
 execution_target TEXT NOT NULL, task_id TEXT NOT NULL,
 PRIMARY KEY(workspace_id,source_action_id,execution_target),
 FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
"""


def _helpers():
    # Imported on use to keep storage.py's existing exception/export contracts.
    from meeting_agent.storage import Conflict, Forbidden, NotFound, _hash, _json, _now
    return Conflict, Forbidden, NotFound, _hash, _json, _now


class RefactorStoreMixin:
    @staticmethod
    def _assert_legacy_path(connection, workspace_id, run_id):
        Conflict, _, _, _, _, _ = _helpers()
        if connection.execute("""SELECT 1 FROM refactor_runs WHERE workspace_id=? AND run_id=?
            UNION SELECT 1 FROM refactor_run_intents WHERE workspace_id=? AND run_id=?
            UNION SELECT 1 FROM proposal_revisions WHERE workspace_id=? AND run_id=?""",
            (workspace_id, run_id, workspace_id, run_id, workspace_id, run_id)).fetchone():
            raise Conflict("versioned runs cannot use legacy proposal methods", "versioned_path_required")

    def _assert_legacy_source(self, connection, workspace_id, run_id):
        Conflict, _, _, _, _, _ = _helpers()
        run = self._require(connection, "runs", workspace_id, run_id)
        source = self._meeting_result(connection, self._require(connection, "meetings", workspace_id, run["meeting_id"]))
        frozen = connection.execute("SELECT source_revision FROM legacy_run_sources WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
        chunks = list(connection.execute("SELECT * FROM chunks WHERE workspace_id=? AND meeting_id=? ORDER BY ordinal", (workspace_id, run["meeting_id"])))
        if (frozen is None or frozen["source_revision"] != source["source_revision"]
                or "".join(chunk["text"] for chunk in chunks) != source["transcript"]
                or any(source["transcript"][chunk["char_start"]:chunk["char_end"]] != chunk["text"] for chunk in chunks)):
            raise Conflict("legacy source changed; a new run and approval are required", "source_revision_conflict")

    @staticmethod
    def _source_digest(meeting: dict) -> str:
        _, _, _, digest, _, _ = _helpers()
        return digest({key: meeting.get(key) for key in (
            "transcript", "meeting_date", "meeting_timezone", "segments",
        )})

    def _source_snapshot(self, connection, workspace_id, meeting_id):
        _, _, _, _, serialize, now = _helpers()
        meeting = self._meeting_result(connection, self._require(
            connection, "meetings", workspace_id, meeting_id,
        ))
        revision = meeting["source_revision"]
        connection.execute(
            "INSERT OR IGNORE INTO source_versions VALUES(?,?,?,?,?)",
            (workspace_id, meeting_id, revision, serialize(meeting), now()),
        )
        return meeting

    def get_source_version(self, workspace_id: str, meeting_id: str, source_revision: str) -> dict:
        _, _, NotFound, _, _, _ = _helpers()
        with self._connection() as connection:
            self._require(connection, "meetings", workspace_id, meeting_id)
            row = connection.execute(
                "SELECT snapshot FROM source_versions WHERE workspace_id=? AND meeting_id=? AND source_revision=?",
                (workspace_id, meeting_id, source_revision),
            ).fetchone()
            if row is None:
                raise NotFound("source version not found")
            return json.loads(row["snapshot"])

    def initialize_refactor_run(self, workspace_id: str, run_id: str,
                                metadata: dict, budget_limits: dict) -> dict:
        Conflict, _, _, _, serialize, _ = _helpers()
        if any(not isinstance(value, int) or value < 0 for value in budget_limits.values()):
            raise ValueError("budget limits must be nonnegative integers")
        with self._connection(write=True) as connection:
            run = self._require(connection, "runs", workspace_id, run_id)
            source = self._source_snapshot(connection, workspace_id, run["meeting_id"])
            bound = connection.execute("SELECT source_revision FROM legacy_run_sources WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
            if bound is not None and bound["source_revision"] != source["source_revision"]:
                raise Conflict("source changed before run contract initialization", "source_revision_conflict")
            metadata = deepcopy(metadata)
            if metadata.get("source_revision", source["source_revision"]) != source["source_revision"]:
                raise Conflict("source version changed", "source_revision_conflict")
            metadata["source_revision"] = source["source_revision"]
            metadata.setdefault("workflow_version", "reliability-v1")
            metadata.setdefault("state_schema_version", 2)
            existing = connection.execute(
                "SELECT metadata FROM refactor_runs WHERE workspace_id=? AND run_id=?", (workspace_id, run_id),
            ).fetchone()
            if existing is not None:
                if json.loads(existing["metadata"]) != metadata:
                    raise Conflict("run configuration is frozen", "config_snapshot_conflict")
                limits = {row["kind"]: row["limit_value"] for row in connection.execute(
                    "SELECT * FROM run_budgets WHERE workspace_id=? AND run_id=?", (workspace_id, run_id),
                )}
                if limits != budget_limits:
                    raise Conflict("run budgets are frozen", "config_snapshot_conflict")
            else:
                connection.execute("INSERT INTO refactor_runs VALUES(?,?,?)", (workspace_id, run_id, serialize(metadata)))
                connection.executemany("INSERT INTO run_budgets VALUES(?,?,?,?,0)", [
                    (workspace_id, run_id, kind, limit) for kind, limit in budget_limits.items()
                ])
                self._refactor_event(connection, workspace_id, run_id, "run_contract_frozen", {
                    "workflow_version": metadata["workflow_version"], "source_revision": source["source_revision"],
                })
        return self.get_refactor_run(workspace_id, run_id)

    def get_refactor_run(self, workspace_id: str, run_id: str) -> dict | None:
        with self._connection() as connection:
            self._require(connection, "runs", workspace_id, run_id)
            row = connection.execute("SELECT metadata FROM refactor_runs WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
            if row is None:
                return None
            return {
                "metadata": json.loads(row["metadata"]),
                "budget": {row["kind"]: {"limit": row["limit_value"], "used": row["used"]} for row in connection.execute(
                    "SELECT * FROM run_budgets WHERE workspace_id=? AND run_id=?", (workspace_id, run_id))},
                "operations": [self._decode(row) for row in connection.execute(
                    "SELECT * FROM run_operations WHERE workspace_id=? AND run_id=? ORDER BY created_at,operation_key", (workspace_id, run_id))],
                "windows": self._scan_windows(connection, workspace_id, run_id),
            }

    def register_run_evidence(self, workspace_id: str, run_id: str, evidence: list,
                              evidence_units: list[dict]) -> None:
        """Persist only the catalog the caller actually sent to a model stage.

        The workflow is the trusted caller; clients cannot populate this ledger.
        Repeated context across scan windows is harmless and immutable.
        """
        from meeting_agent.evidence_units import _unit_registry
        from meeting_agent.schemas import Chunk

        Conflict, Forbidden, _, _, serialize, _ = _helpers()
        chunks = {chunk.chunk_id: chunk.model_dump(mode="json") for raw in evidence
                  for chunk in [raw if isinstance(raw, Chunk) else Chunk.model_validate(raw)]}
        units = _unit_registry(evidence_units)
        with self._connection(write=True) as connection:
            run = self._require(connection, "runs", workspace_id, run_id)
            source = self._source_snapshot(connection, workspace_id, run["meeting_id"])
            for entry in [*chunks.values(), *units.values()]:
                start, end = entry["char_start"], entry["char_end"]
                text = entry.get("text", entry.get("quote"))
                if (entry.get("workspace_id") != workspace_id or entry["meeting_id"] != run["meeting_id"]
                        or entry.get("source_revision") != source["source_revision"]
                        or start < 0 or source["transcript"][start:end] != text):
                    raise Forbidden("evidence catalog source mismatch", "citation_source_invalid")
            for unit in units.values():
                chunk = chunks.get(unit["chunk_id"])
                if chunk is None or not chunk["char_start"] <= unit["char_start"] < unit["char_end"] <= chunk["char_end"]:
                    raise Forbidden("evidence unit outside supplied chunk", "citation_source_invalid")
            for kind, entries in (("chunk", chunks), ("unit", units)):
                for entry_id, entry in entries.items():
                    existing = connection.execute("SELECT payload FROM run_evidence_catalog WHERE workspace_id=? AND run_id=? AND kind=? AND entry_id=?", (workspace_id, run_id, kind, entry_id)).fetchone()
                    if existing and json.loads(existing["payload"]) != entry:
                        raise Conflict("evidence catalog entry changed", "evidence_catalog_conflict")
                    connection.execute("INSERT OR IGNORE INTO run_evidence_catalog VALUES(?,?,?,?,?)", (workspace_id, run_id, kind, entry_id, serialize(entry)))

    def _reserve_operation(self, connection, workspace_id, run_id, operation_key,
                           input_fingerprint, kind, units):
        Conflict, Forbidden, _, _, _, now = _helpers()
        if units < 0:
            raise ValueError("reservation units must be nonnegative")
        run = self._require(connection, "runs", workspace_id, run_id)
        existing = connection.execute(
            "SELECT * FROM run_operations WHERE workspace_id=? AND run_id=? AND operation_key=?",
            (workspace_id, run_id, operation_key),
        ).fetchone()
        if existing is not None:
            if existing["input_fingerprint"] != input_fingerprint or existing["kind"] != kind or existing["units"] != units:
                raise Conflict("operation input changed", "operation_input_conflict")
            if existing["status"] != "completed":
                raise Conflict("prior operation has no committed result; a new attempt consumes budget", "operation_incomplete")
            return self._decode(existing)
        if run["status"] in {"cancelled", "budget_exhausted", "completed"}:
            raise Forbidden("run cannot reserve further operations", "run_terminal")
        if units:
            budget = connection.execute(
                "SELECT * FROM run_budgets WHERE workspace_id=? AND run_id=? AND kind=?", (workspace_id, run_id, kind),
            ).fetchone()
            if budget is None or budget["used"] + units > budget["limit_value"]:
                raise Forbidden("run budget exhausted", "budget_exhausted")
            connection.execute("UPDATE run_budgets SET used=used+? WHERE workspace_id=? AND run_id=? AND kind=?", (units, workspace_id, run_id, kind))
        stamp = now()
        connection.execute("INSERT INTO run_operations VALUES(?,?,?,?,?,?,?,NULL,NULL,?,?)", (
            workspace_id, run_id, operation_key, input_fingerprint, kind, units, "reserved", stamp, stamp,
        ))
        self._refactor_event(connection, workspace_id, run_id, "operation_reserved", {"operation_key": operation_key, "kind": kind, "units": units})
        return self._decode(connection.execute(
            "SELECT * FROM run_operations WHERE workspace_id=? AND run_id=? AND operation_key=?", (workspace_id, run_id, operation_key),
        ).fetchone())

    def reserve_operation(self, workspace_id: str, run_id: str, operation_key: str,
                          input_fingerprint: str, kind: str = "model_calls", units: int = 1) -> dict:
        with self._connection(write=True) as connection:
            return self._reserve_operation(connection, workspace_id, run_id, operation_key, input_fingerprint, kind, units)

    def _finish_operation(self, workspace_id, run_id, operation_key, result, error):
        Conflict, _, NotFound, _, serialize, now = _helpers()
        status = "completed" if error is None else "failed"
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            row = connection.execute("SELECT * FROM run_operations WHERE workspace_id=? AND run_id=? AND operation_key=?", (workspace_id, run_id, operation_key)).fetchone()
            if row is None:
                raise NotFound("operation reservation not found")
            if row["status"] != "reserved":
                if row["status"] == status and self._decode(row)["result"] == result and self._decode(row)["error"] == error:
                    return self._decode(row)
                raise Conflict("operation result is immutable", "operation_result_conflict")
            connection.execute("UPDATE run_operations SET status=?,result=?,error=?,updated_at=? WHERE workspace_id=? AND run_id=? AND operation_key=?", (
                status, None if result is None else serialize(result), None if error is None else serialize(error), now(), workspace_id, run_id, operation_key,
            ))
            self._refactor_event(connection, workspace_id, run_id, "operation_" + status, {"operation_key": operation_key})
            return self._decode(connection.execute("SELECT * FROM run_operations WHERE workspace_id=? AND run_id=? AND operation_key=?", (workspace_id, run_id, operation_key)).fetchone())

    def complete_operation(self, workspace_id, run_id, operation_key, result):
        return self._finish_operation(workspace_id, run_id, operation_key, result, None)

    def fail_operation(self, workspace_id, run_id, operation_key, error):
        return self._finish_operation(workspace_id, run_id, operation_key, None, error)

    def consume_budget(self, workspace_id: str, run_id: str, kind: str,
                       operation_key: str, limit: int | None = None) -> int:
        Conflict, _, _, digest, _, now = _helpers()
        with self._connection(write=True) as connection:
            budget = connection.execute("SELECT * FROM run_budgets WHERE workspace_id=? AND run_id=? AND kind=?", (workspace_id, run_id, kind)).fetchone()
            if limit is not None and budget is not None and budget["limit_value"] != limit:
                raise Conflict("budget cannot change during a run", "config_snapshot_conflict")
            self._reserve_operation(connection, workspace_id, run_id, operation_key, digest({"kind": kind}), kind, 1)
            connection.execute("UPDATE run_operations SET status='completed',result='null',updated_at=? WHERE workspace_id=? AND run_id=? AND operation_key=?", (now(), workspace_id, run_id, operation_key))
            return connection.execute("SELECT used FROM run_budgets WHERE workspace_id=? AND run_id=? AND kind=?", (workspace_id, run_id, kind)).fetchone()["used"]

    def reserve_model_attempt(self, workspace_id: str, run_id: str, operation_key: str,
                              *, input_chars: int, output_chars: int,
                              processing_seconds: int, attempts: int = 1) -> dict:
        """Atomically reserve all conservative bounds for a provider attempt.

        All dimensions are integer upper bounds supplied by the frozen workflow
        policy. A failure in any dimension rolls back this entire reservation;
        successful reservations never refund unknown external-call outcomes.
        """
        _, _, _, digest, _, now = _helpers()
        dimensions = {"model_calls": attempts, "input_chars": input_chars,
                      "output_chars": output_chars, "processing_seconds": processing_seconds}
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in dimensions.values()) or attempts < 1:
            raise ValueError("attempt budget bounds must be nonnegative integers, with at least one call")
        fingerprint = digest(dimensions)
        used = {}
        with self._connection(write=True) as connection:
            for kind, units in dimensions.items():
                key = f"{operation_key}:{kind}"
                self._reserve_operation(connection, workspace_id, run_id, key, fingerprint, kind, units)
                connection.execute("UPDATE run_operations SET status='completed',result='null',updated_at=? WHERE workspace_id=? AND run_id=? AND operation_key=?", (now(), workspace_id, run_id, key))
                row = connection.execute("SELECT used FROM run_budgets WHERE workspace_id=? AND run_id=? AND kind=?", (workspace_id, run_id, kind)).fetchone()
                used[kind] = 0 if row is None else row["used"]
        return used

    def plan_scan_windows(self, workspace_id: str, run_id: str, windows: list[dict]) -> list[dict]:
        Conflict, _, _, _, serialize, _ = _helpers()
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            existing = self._scan_windows(connection, workspace_id, run_id)
            if existing:
                if [item["specification"] for item in existing] != windows:
                    raise Conflict("scan plan is immutable", "scan_plan_conflict")
            else:
                for spec in windows:
                    connection.execute("INSERT INTO scan_windows VALUES(?,?,?,?,?,NULL,NULL)", (
                        workspace_id, run_id, spec.get("window_id", spec.get("id")), serialize(spec), "planned",
                    ))
        return self.get_scan_windows(workspace_id, run_id)

    @staticmethod
    def _scan_windows(connection, workspace_id, run_id):
        values = []
        for row in connection.execute("SELECT * FROM scan_windows WHERE workspace_id=? AND run_id=? ORDER BY rowid", (workspace_id, run_id)):
            item = dict(row)
            for key in ("specification", "result", "error"):
                item[key] = None if item[key] is None else json.loads(item[key])
            values.append(item)
        return values

    def get_scan_windows(self, workspace_id, run_id):
        with self._connection() as connection:
            self._require(connection, "runs", workspace_id, run_id)
            return self._scan_windows(connection, workspace_id, run_id)

    def save_scan_window(self, workspace_id, run_id, window_id, status, result=None, error=None):
        Conflict, _, NotFound, _, serialize, _ = _helpers()
        if status not in {"planned", "extracted", "failed", "skipped"}:
            raise ValueError("invalid window status")
        if status == "extracted" and result is None:
            raise ValueError("successful extraction requires a parsed result, including an empty action list")
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            row = connection.execute("SELECT * FROM scan_windows WHERE workspace_id=? AND run_id=? AND window_id=?", (workspace_id, run_id, window_id)).fetchone()
            if row is None:
                raise NotFound("scan window not found")
            if row["status"] == "extracted":
                if status != "extracted" or json.loads(row["result"]) != result:
                    raise Conflict("successful window result is immutable", "window_result_conflict")
                return
            connection.execute("UPDATE scan_windows SET status=?,result=?,error=? WHERE workspace_id=? AND run_id=? AND window_id=?", (
                status, None if result is None else serialize(result), None if error is None else serialize(error), workspace_id, run_id, window_id,
            ))
            self._refactor_event(connection, workspace_id, run_id, "scan_window_" + status, {"window_id": window_id})

    @staticmethod
    def _refactor_event(connection, workspace_id, run_id, event, data):
        _, _, _, _, serialize, now = _helpers()
        connection.execute("INSERT INTO events(workspace_id,run_id,event,data,created_at) VALUES(?,?,?,?,?)", (workspace_id, run_id, event, serialize(data), now()))

    @staticmethod
    def _current_revision(connection, workspace_id, run_id):
        return connection.execute("SELECT * FROM proposal_revisions WHERE workspace_id=? AND run_id=? ORDER BY revision DESC LIMIT 1", (workspace_id, run_id)).fetchone()

    def _has_versioned_proposal(self, workspace_id, run_id):
        with self._connection() as connection:
            return self._current_revision(connection, workspace_id, run_id) is not None

    def _revision_result(self, connection, row):
        result = dict(row)
        result.update(json.loads(result.pop("snapshot")))
        result["revision_number"] = result["revision"]
        result["execution_result"] = None if result["execution_result"] is None else json.loads(result["execution_result"])
        result["human_changes"] = [{**dict(event), "changes": json.loads(event["changes"])} for event in connection.execute(
            "SELECT * FROM human_change_events WHERE workspace_id=? AND run_id=? AND revision<=? ORDER BY revision,event_id",
            (row["workspace_id"], row["run_id"], row["revision"]),
        )]
        return result

    def list_proposal_versions(self, workspace_id: str, run_id: str) -> list[dict]:
        with self._connection() as connection:
            self._require(connection, "runs", workspace_id, run_id)
            return [self._revision_result(connection, row) for row in connection.execute(
                "SELECT * FROM proposal_revisions WHERE workspace_id=? AND run_id=? ORDER BY revision", (workspace_id, run_id),
            )]

    def _canonical_actions(self, actions):
        values = [Action.model_validate(action).model_dump(mode="json") for action in actions]
        for index, action in enumerate(values):
            action["item_id"] = action.get("item_id") or f"item_{index + 1}"
        if len({action["item_id"] for action in values}) != len(values):
            raise ValueError("item IDs must be unique")
        return values

    @staticmethod
    def _selected(actions, selected_item_ids):
        Conflict, _, _, _, _, _ = _helpers()
        valid = [action["item_id"] for action in actions]
        selected = valid if selected_item_ids is None else list(selected_item_ids)
        if len(set(selected)) != len(selected) or set(selected) - set(valid):
            raise Conflict("selected item IDs must be unique members of this revision", "invalid_selection")
        return selected

    def _insert_revision(self, connection, workspace_id, run_id, revision, actions,
                          source_revision, actor_id, selected_item_ids, target,
                          expires_at=None, previous_hash=None, diff=None):
        _, Forbidden, _, digest, serialize, now = _helpers()
        if target != "local_tasks":
            raise Forbidden("unsupported execution target", "execution_target_forbidden")
        if expires_at is not None:
            expires_at = datetime.fromisoformat(expires_at)
            if expires_at.tzinfo is None:
                raise ValueError("expiry must include a timezone")
            expires_at = expires_at.astimezone(UTC).isoformat()
        snapshot = {
            "hash_schema_version": 2, "proposal_id": f"p_{run_id}", "revision": revision,
            "workspace_id": workspace_id, "run_id": run_id, "source_revision": source_revision,
            "actions": actions, "selected_item_ids": self._selected(actions, selected_item_ids),
            "execution_target": target, "creator": actor_id, "previous_hash": previous_hash,
            "diff": diff or [], "expires_at": expires_at,
        }
        snapshot["review_issues"] = [
            {"item_id": action["item_id"], "field": "owner",
             "code": "owner_missing_requires_clarification",
             "blocking": action["item_id"] in snapshot["selected_item_ids"]}
            for action in actions if not action.get("owner")
        ]
        status = "needs_review" if any(issue["blocking"] for issue in snapshot["review_issues"]) else "awaiting_approval"
        run = self._require(connection, "runs", workspace_id, run_id)
        source = self._source_snapshot(connection, workspace_id, run["meeting_id"])
        snapshot["source_relations"] = self._source_relations(connection, workspace_id, run, source, actions, target)
        proposal_hash = digest(snapshot)
        stamp = now()
        connection.execute("""INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(workspace_id,run_id) DO UPDATE SET proposal_hash=excluded.proposal_hash,
            actions=excluded.actions,status='pending',decision=NULL,decided_at=NULL,executed_at=NULL""", (
            workspace_id, run_id, proposal_hash, serialize(actions), "pending", None, stamp, None, None,
        ))
        connection.execute("INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            workspace_id, run_id, revision, proposal_hash, serialize(snapshot), status,
            None, None, None, expires_at, stamp, None, None,
        ))
        self._refactor_event(connection, workspace_id, run_id, "proposal_version_published", {
            "revision": revision, "proposal_hash": proposal_hash, "previous_hash": previous_hash,
        })
        return self._revision_result(connection, self._current_revision(connection, workspace_id, run_id))

    def save_versioned_proposal(self, workspace_id: str, run_id: str, actions: list[dict],
                                actor_id: str = "system", selected_item_ids=None,
                                execution_target: str = "local_tasks", expires_at=None,
                                allow_review: bool = False) -> dict:
        Conflict, Forbidden, _, _, _, _ = _helpers()
        canonical = self._canonical_actions(actions)
        with self._connection(write=True) as connection:
            run = self._require(connection, "runs", workspace_id, run_id)
            if run["mode"] != "actions":
                raise Forbidden("qa runs cannot create proposals")
            source = self._source_snapshot(connection, workspace_id, run["meeting_id"])
            frozen = connection.execute("SELECT metadata FROM refactor_runs WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
            if frozen and json.loads(frozen["metadata"])["source_revision"] != source["source_revision"]:
                raise Conflict("source changed during run", "source_revision_conflict")
            existing = self._current_revision(connection, workspace_id, run_id)
            if existing:
                original = connection.execute("SELECT * FROM proposal_revisions WHERE workspace_id=? AND run_id=? AND revision=1", (workspace_id, run_id)).fetchone()
                snapshot = json.loads(original["snapshot"])
                if (snapshot["actions"] != canonical or snapshot["execution_target"] != execution_target
                        or snapshot["selected_item_ids"] != self._selected(canonical, selected_item_ids)):
                    raise Conflict("proposal content is immutable", "proposal_content_conflict")
                return self._revision_result(connection, existing)
            if connection.execute("SELECT 1 FROM proposals WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone():
                raise Conflict("legacy proposals retain their original hash; create a new run", "legacy_proposal_conflict")
            self._validate_action_sources(connection, workspace_id, run, canonical, source,
                                          allow_missing_owner=allow_review)
            return self._insert_revision(connection, workspace_id, run_id, 1, canonical,
                source["source_revision"], actor_id, selected_item_ids, execution_target, expires_at)

    def _assert_current(self, connection, workspace_id, run_id, proposal_hash, revision=None):
        Conflict, _, NotFound, digest, _, _ = _helpers()
        row = self._current_revision(connection, workspace_id, run_id)
        if row is None:
            raise NotFound("versioned proposal not found")
        if row["proposal_hash"] != proposal_hash or revision is not None and row["revision"] != revision:
            raise Conflict("proposal version does not match current content", "proposal_revision_conflict")
        if digest(json.loads(row["snapshot"])) != row["proposal_hash"]:
            raise Conflict("stored proposal snapshot does not match its approved hash", "proposal_integrity_conflict")
        return row

    def _assert_live_source(self, connection, workspace_id, run_id, row):
        Conflict, Forbidden, _, _, _, _ = _helpers()
        run = self._require(connection, "runs", workspace_id, run_id)
        if run["status"] == "cancelled":
            raise Forbidden("run cancelled", "run_terminal")
        source = self._meeting_result(connection, self._require(connection, "meetings", workspace_id, run["meeting_id"]))
        if source["source_revision"] != json.loads(row["snapshot"])["source_revision"]:
            raise Conflict("proposal source version changed", "source_revision_conflict")
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) <= datetime.now(UTC):
            raise Conflict("proposal expired", "proposal_expired")
        return run, source

    def edit_proposal(self, workspace_id: str, run_id: str, *, base_revision: int,
                      base_hash: str, patches: dict[str, dict], reason: str,
                      idempotency_key: str, actor_id: str, selected_item_ids=None) -> dict:
        Conflict, Forbidden, _, digest, serialize, now = _helpers()
        if not actor_id or not reason.strip():
            raise Forbidden("editing requires an authenticated actor and reason", "actor_required")
        allowed = {"title", "owner", "due_date", "condition_status", "duplicate_resolution"}
        if any(not isinstance(patch, dict) or set(patch) - allowed for patch in patches.values()):
            raise Conflict("proposal patch contains a noneditable field", "invalid_proposal_patch")
        if any("duplicate_resolution" in patch and patch["duplicate_resolution"] != "confirmed_distinct" for patch in patches.values()):
            raise Conflict("duplicate resolution requires an explicit distinct-task confirmation", "invalid_proposal_patch")
        request_hash = digest({"base_revision": base_revision, "base_hash": base_hash, "patches": patches,
            "reason": reason, "actor_id": actor_id, "selected_item_ids": selected_item_ids})
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            replay = connection.execute("SELECT * FROM proposal_edit_requests WHERE workspace_id=? AND run_id=? AND idempotency_key=?", (workspace_id, run_id, idempotency_key)).fetchone()
            if replay:
                if replay["input_hash"] != request_hash:
                    raise Conflict("edit idempotency key input changed", "edit_idempotency_conflict")
                row = connection.execute("SELECT * FROM proposal_revisions WHERE workspace_id=? AND run_id=? AND revision=?", (workspace_id, run_id, replay["revision"])).fetchone()
                return self._revision_result(connection, row)
            base = self._assert_current(connection, workspace_id, run_id, base_hash, base_revision)
            run, source = self._assert_live_source(connection, workspace_id, run_id, base)
            if base["status"] not in {"awaiting_approval", "needs_review"}:
                raise Conflict("only unapproved proposals can be edited", "proposal_state_conflict")
            snapshot = json.loads(base["snapshot"])
            actions = deepcopy(snapshot["actions"])
            if set(patches) - {action["item_id"] for action in actions}:
                raise Conflict("patch item is not in this proposal", "invalid_proposal_patch")
            changes = []
            human_changes = {}
            for action in actions:
                for field, value in patches.get(action["item_id"], {}).items():
                    if action.get(field) == value:
                        continue
                    event_id = f"hc_{uuid4().hex}"
                    changes.append({"event_id": event_id, "item_id": action["item_id"], "field": field, "before": action.get(field), "after": value})
                    human_changes[event_id] = {"item_id": action["item_id"], "field": field, "value": value}
                    action[field] = value
                    action.setdefault("field_support", {})[field] = {
                        "origin": "human_override", "support": "supported", "supporting_evidence_ids": [],
                        "contradicting_evidence_ids": [], "derivation": None, "human_change_event_id": event_id,
                    }
                    if field == "due_date":
                        action["due_raw"] = None
                        action["due_date_derivation"] = None
                        action["due_date_ambiguous"] = False
            selected = snapshot["selected_item_ids"] if selected_item_ids is None else selected_item_ids
            canonical = self._canonical_actions(actions)
            # Human edits cannot mutate citations, source IDs, semantic status, or
            # insert new tasks. The untouched source and field checks remain valid.
            self._validate_action_sources(connection, workspace_id, run, canonical, source,
                                          allow_human=True, human_changes=human_changes,
                                          allow_missing_owner=True)
            connection.execute("UPDATE proposal_revisions SET status='superseded' WHERE workspace_id=? AND run_id=? AND revision=?", (workspace_id, run_id, base_revision))
            self._insert_revision(connection, workspace_id, run_id, base_revision + 1, canonical,
                snapshot["source_revision"], actor_id, selected, snapshot["execution_target"],
                base["expires_at"], base_hash, changes)
            for change in changes:
                connection.execute("INSERT INTO human_change_events VALUES(?,?,?,?,?,?,?,?)", (
                    change["event_id"], workspace_id, run_id, base_revision + 1, actor_id, reason, serialize([change]), now(),
                ))
            connection.execute("INSERT INTO proposal_edit_requests VALUES(?,?,?,?,?)", (workspace_id, run_id, idempotency_key, request_hash, base_revision + 1))
            self._refactor_event(connection, workspace_id, run_id, "proposal_edited", {"revision": base_revision + 1, "human_change_event_ids": list(human_changes), "actor_id": actor_id})
            return self._revision_result(connection, self._current_revision(connection, workspace_id, run_id))

    def cancel_proposal(self, workspace_id, run_id, *, base_revision, base_hash, reason, actor_id):
        Conflict, Forbidden, _, _, _, _ = _helpers()
        if not actor_id or not reason.strip():
            raise Forbidden("cancellation requires actor and reason", "actor_required")
        with self._connection(write=True) as connection:
            row = self._assert_current(connection, workspace_id, run_id, base_hash, base_revision)
            if row["status"] == "cancelled":
                return self._revision_result(connection, row)
            if row["status"] not in {"awaiting_approval", "needs_review", "approved"}:
                raise Conflict("proposal cannot be cancelled", "proposal_state_conflict")
            connection.execute("UPDATE proposal_revisions SET status='cancelled' WHERE workspace_id=? AND run_id=? AND revision=?", (workspace_id, run_id, base_revision))
            connection.execute("UPDATE proposals SET status='rejected' WHERE workspace_id=? AND run_id=?", (workspace_id, run_id))
            self._refactor_event(connection, workspace_id, run_id, "proposal_cancelled", {"revision": base_revision, "actor_id": actor_id, "reason": reason})
            return self._revision_result(connection, self._current_revision(connection, workspace_id, run_id))

    def _decide_version(self, workspace_id, run_id, proposal_hash, decision, actor_id, revision, target):
        Conflict, Forbidden, _, _, _, now = _helpers()
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        if not actor_id:
            raise Forbidden("approval requires authenticated actor", "actor_required")
        with self._connection(write=True) as connection:
            row = self._assert_current(connection, workspace_id, run_id, proposal_hash, revision)
            run, source = self._assert_live_source(connection, workspace_id, run_id, row)
            snapshot = json.loads(row["snapshot"])
            if snapshot["execution_target"] != target:
                raise Conflict("execution target does not match approval", "execution_target_conflict")
            if row["status"] in {"cancelled", "expired", "superseded"}:
                raise Conflict("proposal is no longer approvable", "proposal_state_conflict")
            if row["decision"] is not None:
                if row["decision"] != decision or row["approved_by"] != actor_id:
                    raise Conflict("approval parameters differ from durable decision", "approval_conflict")
                return self._revision_result(connection, row)
            if row["status"] != "awaiting_approval" and not (decision == "reject" and row["status"] == "needs_review"):
                raise Conflict("proposal is not waiting for approval", "proposal_state_conflict")
            if decision == "approve":
                selected = [action for action in snapshot["actions"] if action["item_id"] in snapshot["selected_item_ids"]]
                self._validate_action_sources(connection, workspace_id, run, selected, source, allow_human=True)
            stamp = now()
            status = "approved" if decision == "approve" else "rejected"
            connection.execute("UPDATE proposal_revisions SET status=?,decision=?,approved_by=?,decided_at=? WHERE workspace_id=? AND run_id=? AND revision=?", (status, decision, actor_id, stamp, workspace_id, run_id, row["revision"]))
            connection.execute("UPDATE proposals SET status=?,decision=?,decided_at=? WHERE workspace_id=? AND run_id=?", (status, decision, stamp, workspace_id, run_id))
            self._refactor_event(connection, workspace_id, run_id, "proposal_" + status, {"revision": row["revision"], "proposal_hash": proposal_hash, "actor_id": actor_id, "execution_target": target})
            return self._revision_result(connection, self._current_revision(connection, workspace_id, run_id))

    def _validate_action_sources(self, connection, workspace_id, run, actions, source, allow_human=False,
                                 human_changes=None, allow_missing_owner=False):
        from meeting_agent.validation import is_human_completable_error, validate_draft

        _, Forbidden, _, _, _, _ = _helpers()
        chunks = {row["chunk_id"]: row for row in connection.execute("SELECT * FROM chunks WHERE workspace_id=? AND meeting_id=?", (workspace_id, run["meeting_id"]))}
        for action in actions:
            source_quote = action.get("source_action_quote")
            if source_quote and not any(source_quote in cite["quote"] for cite in action["citations"]):
                raise Forbidden("action anchor is outside its supplied evidence", "source_anchor_invalid")
            if action.get("semantic_status", "confirmed") not in {"confirmed", "conditional"}:
                raise Forbidden("unconfirmed actions cannot be published", "action_not_confirmed")
            for support in action.get("field_support", {}).values():
                if support["origin"].startswith("human_") and not allow_human:
                    raise Forbidden("model cannot author human field provenance", "human_provenance_forbidden")
            # validate_draft below is the shared field-support authority. An
            # unknown nullable value can retain insufficient/ambiguous support;
            # rejecting every such annotation here disagreed with workflow
            # validation and failed otherwise valid proposals after review.
            condition_status = action.get("condition_status", "unknown")
            condition_support = action.get("field_support", {}).get("condition_status", {})
            if action.get("condition") and condition_status in {"fulfilled", "waived_by_human"}:
                if not condition_support or condition_support.get("support") != "supported":
                    raise Forbidden("condition fulfillment needs explicit support", "condition_support_required")
                if condition_status == "waived_by_human" and (not allow_human or condition_support.get("origin") != "human_override"):
                    raise Forbidden("condition waiver requires authenticated human change", "human_provenance_forbidden")
            for citation in action["citations"]:
                if (citation.get("workspace_id") not in {None, workspace_id}
                        or citation.get("meeting_id") not in {None, run["meeting_id"]}
                        or citation.get("source_revision") not in {None, source["source_revision"]}):
                    raise Forbidden("citation source scope does not match", "citation_source_invalid")
                chunk = chunks.get(citation["chunk_id"])
                if chunk is None:
                    # Full-scan evidence is identified by exact coordinates and
                    # source version, never by a guessed match elsewhere.
                    start, end = citation.get("char_start"), citation.get("char_end")
                    if (start is None or end is None or citation.get("source_revision") != source["source_revision"]
                            or start < 0 or end > len(source["transcript"])
                            or source["transcript"][start:end] != citation["quote"]):
                        raise Forbidden("citation is not authorized source evidence", "citation_source_invalid")
                elif citation["quote"] not in chunk["text"]:
                    raise Forbidden("citation text does not match source", "citation_source_invalid")
                elif citation.get("char_start") is not None or citation.get("char_end") is not None:
                    start, end = citation.get("char_start"), citation.get("char_end")
                    if (start is None or end is None or start < chunk["char_start"] or end > chunk["char_end"]
                            or source["transcript"][start:end] != citation["quote"]):
                        raise Forbidden("citation coordinates do not match source", "citation_source_invalid")
        catalog = {"chunk": [], "unit": []}
        for row in connection.execute("SELECT kind,payload FROM run_evidence_catalog WHERE workspace_id=? AND run_id=?", (workspace_id, run["run_id"])):
            catalog[row["kind"]].append(json.loads(row["payload"]))
        authorized_changes = {}
        if allow_human:
            for row in connection.execute("SELECT event_id,changes FROM human_change_events WHERE workspace_id=? AND run_id=?", (workspace_id, run["run_id"])):
                for change in json.loads(row["changes"]):
                    authorized_changes[row["event_id"]] = {"item_id": change["item_id"], "field": change["field"], "value": change["after"]}
            authorized_changes.update(human_changes or {})
        if not actions:
            return
        errors = validate_draft({"actions": actions}, catalog["chunk"], mode="actions",
            evidence_units=catalog["unit"], workspace_id=workspace_id, meeting_id=run["meeting_id"],
            source_revision=source["source_revision"], transcript=source["transcript"],
            strict_semantics=True, meeting_date=source["meeting_date"],
            meeting_timezone=source.get("meeting_timezone"),
            authorized_human_event_ids=set(authorized_changes), authorized_human_changes=authorized_changes)
        if allow_missing_owner:
            errors = [error for error in errors if not is_human_completable_error(error)]
        if errors:
            raise Forbidden("proposal fields failed deterministic validation", "field_validation_failed")

    def _source_action(self, connection, workspace_id, run, source, action):
        _, _, _, digest, _, _ = _helpers()
        anchors = []
        # A literal task phrase supplies a source-backed discriminator even when
        # two independent tasks occur in the same citation. Generated paraphrases
        # without a unique source phrase deliberately remain unproven identities.
        title = action.get("source_action_quote") or action["title"]
        if not action.get("source_action_quote") and action.get("field_support", {}).get("title", {}).get("origin", "").startswith("human_"):
            # Editing the display title cannot create, remove or retarget source
            # identity. Older proposals may have no explicit anchor; use their
            # immutable original title rather than inventing a citation.
            original = connection.execute("SELECT snapshot FROM proposal_revisions WHERE workspace_id=? AND run_id=? AND revision=1",
                                          (workspace_id, run["run_id"])).fetchone()
            original_action = next((item for item in json.loads(original["snapshot"])["actions"]
                                    if item["item_id"] == action["item_id"]), None) if original else None
            if original_action is None or original_action.get("field_support", {}).get("title", {}).get("origin", "").startswith("human_"):
                # A handoff may be corrected before its first proposal exists.
                # Its immutable candidate title supplies the original identity;
                # the corrected display title must never retarget source anchors.
                packet = connection.execute("SELECT snapshot,packet_hash FROM review_packets WHERE workspace_id=? AND run_id=?",
                                            (workspace_id, run["run_id"])).fetchone()
                if packet and digest(json.loads(packet["snapshot"])) == packet["packet_hash"]:
                    original_action = next((item for item in json.loads(packet["snapshot"])["actions"]
                                            if item["item_id"] == action["item_id"]), None)
            if original_action is None:
                return None, []
            title = original_action.get("source_action_quote") or original_action["title"]
        for citation in action["citations"]:
            row = connection.execute("SELECT char_start,text FROM chunks WHERE workspace_id=? AND meeting_id=? AND chunk_id=?", (workspace_id, run["meeting_id"], citation["chunk_id"])).fetchone()
            if row is not None:
                if citation.get("char_start") is not None:
                    base = citation["char_start"]
                elif row["text"].count(citation["quote"]) == 1:
                    base = row["char_start"] + row["text"].index(citation["quote"])
                else:
                    continue
            else:
                base = citation.get("char_start", -1)
            quote = citation["quote"]
            if base >= 0 and quote.count(title) == 1:
                start = base + quote.index(title)
                anchors.append([start, start + len(title)])
        if not anchors:
            return None, []
        anchors = sorted(set(tuple(anchor) for anchor in anchors))
        return "sa_" + digest({"workspace_id": workspace_id, "meeting_id": run["meeting_id"],
            "source_revision": source["source_revision"], "anchors": anchors}), anchors

    def _task_result(self, connection, row):
        result = self._decode(row)
        metadata = connection.execute("SELECT metadata FROM task_metadata WHERE task_id=?", (row["task_id"],)).fetchone()
        if metadata:
            result.update(json.loads(metadata["metadata"]))
        return result

    @staticmethod
    def _human_action_identity(workspace_id, run, source, action):
        """A person's distinct-task declaration is never a meeting fact.

        Field validation checks the event's actor, item, field and exact value
        before this helper is used. The stable event identity makes replay safe;
        another run cannot inherit it through a model-generated declaration.
        """
        _, _, _, digest, _, _ = _helpers()
        if action.get("duplicate_resolution") != "confirmed_distinct":
            return None
        support = action.get("field_support", {}).get("duplicate_resolution", {})
        event_id = support.get("human_change_event_id")
        if support.get("origin") not in {"human_override", "human_added"} or not event_id:
            return None
        return "ha_" + digest({"workspace_id": workspace_id, "run_id": run["run_id"],
            "source_revision": source["source_revision"], "item_id": action["item_id"],
            "human_change_event_id": event_id})

    def _source_relations(self, connection, workspace_id, run, source, actions, target):
        relations = {}
        for action in actions:
            source_id, anchors = self._source_action(connection, workspace_id, run, source, action)
            relation = {"source_action_id": source_id, "source_anchors": anchors,
                        "identity_origin": "meeting_source_anchor" if source_id else "unresolved",
                        "status": "new" if source_id else "possible_duplicate"}
            existing = None if source_id is None else connection.execute("SELECT t.* FROM source_task_links l JOIN tasks t ON t.task_id=l.task_id WHERE l.workspace_id=? AND l.source_action_id=? AND l.execution_target=?", (workspace_id, source_id, target)).fetchone()
            human_id = self._human_action_identity(workspace_id, run, source, action)
            # A proven exact existing task always wins over a distinct-task
            # declaration. This edit cannot silently override an existing task.
            if existing is None and human_id:
                relation.update({"source_action_id": None, "candidate_source_action_id": source_id,
                    "human_action_id": human_id, "identity_origin": "human_declared_distinct",
                    "identity_confirmation_event_id": action["field_support"]["duplicate_resolution"]["human_change_event_id"],
                    "status": "new"})
                existing = connection.execute("SELECT t.* FROM source_task_links l JOIN tasks t ON t.task_id=l.task_id WHERE l.workspace_id=? AND l.source_action_id=? AND l.execution_target=?", (workspace_id, human_id, target)).fetchone()
            if existing is not None:
                task = self._task_result(connection, existing)
                relation.update({"status": "already_created", "task_id": task["task_id"],
                    "differences": {key: {"existing": task.get(key), "proposed": action.get(key)}
                        for key in ("title", "owner", "due_date", "condition", "condition_status")
                        if task.get(key) != action.get(key)}})
            elif source_id is not None and human_id is None:
                candidates = connection.execute("""SELECT t.task_id,t.title,t.citations,m.metadata FROM tasks t JOIN runs r ON r.run_id=t.run_id
                    JOIN task_metadata m ON m.task_id=t.task_id
                    WHERE t.workspace_id=? AND r.meeting_id=?
                    AND (t.title=? OR json_extract(m.metadata,'$.identity_origin')='human_declared_distinct')
                    AND json_extract(m.metadata,'$.source_revision')=?""", (
                    workspace_id, run["meeting_id"], action["title"], source["source_revision"],
                ))
                for candidate in candidates:
                    citations = json.loads(candidate["citations"])
                    same_unresolved_source = any(
                        cite.get("char_start") is not None and cite.get("char_end") is not None
                        and start < cite["char_end"] and end > cite["char_start"]
                        for start, end in anchors for cite in citations
                    )
                    if candidate["title"] == action["title"] or same_unresolved_source:
                        relation.update({"status": "possible_duplicate", "candidate_task_id": candidate["task_id"]})
                        break
            relations[action["item_id"]] = relation
        return relations

    def _review_merge_aliases(self, connection, workspace_id, run, source, action):
        """Bind explicitly merged source identities to a newly created task.

        The merge decision is covered by revision one's approval hash, while
        each alias is derived from its immutable original source candidate.
        """
        _, _, _, digest, _, _ = _helpers()
        original = connection.execute("SELECT snapshot,proposal_hash FROM proposal_revisions WHERE workspace_id=? AND run_id=? AND revision=1",
                                      (workspace_id, run["run_id"])).fetchone()
        if not original or digest(json.loads(original["snapshot"])) != original["proposal_hash"]:
            return set()
        decision = next((entry for entry in json.loads(original["snapshot"]).get("diff", [])
                         if entry.get("kind") == "human_review_packet"), None)
        if not decision:
            return set()
        packet = connection.execute("SELECT snapshot,packet_hash,status FROM review_packets WHERE workspace_id=? AND run_id=?",
                                    (workspace_id, run["run_id"])).fetchone()
        if (not packet or packet["status"] != "resolved" or packet["packet_hash"] != decision["packet_hash"]
                or digest(json.loads(packet["snapshot"])) != packet["packet_hash"]):
            return set()
        snapshot = json.loads(packet["snapshot"])
        if snapshot["source_revision"] != source["source_revision"]:
            return set()
        candidates = {item["item_id"]: item for item in snapshot["actions"]}
        aliases = set()
        merged = {excluded for excluded, target_item in decision.get("merged_into", {}).items()
                  if target_item == action["item_id"]}
        # Joining citations can produce a composite primary identity when two
        # original source phrases are identical. Preserve the retained target's
        # own original identity as well as every explicitly merged member.
        for identifier in merged | ({action["item_id"]} if merged else set()):
            if identifier in candidates:
                identity, _ = self._source_action(connection, workspace_id, run, source, candidates[identifier])
                if identity:
                    aliases.add(identity)
        return aliases

    def _execute_version(self, workspace_id, run_id, proposal_hash, actor_id, revision, target, authorized):
        Conflict, Forbidden, _, _, serialize, now = _helpers()
        if not actor_id or not authorized:
            raise Forbidden("execution requires current authorization", "execution_unauthorized")
        with self._connection(write=True) as connection:
            row = self._assert_current(connection, workspace_id, run_id, proposal_hash, revision)
            run, source = self._assert_live_source(connection, workspace_id, run_id, row)
            snapshot = json.loads(row["snapshot"])
            if target != snapshot["execution_target"] or actor_id != row["approved_by"]:
                raise Forbidden("execution does not match approved principal and target", "approval_binding_conflict")
            if row["status"] == "executed":
                return json.loads(row["execution_result"])
            if row["status"] != "approved" or run["mode"] != "actions":
                raise Forbidden("only approved action proposals may execute", "proposal_not_approved")
            selected = [action for action in snapshot["actions"] if action["item_id"] in snapshot["selected_item_ids"]]
            if any(not action.get("owner") for action in selected):
                raise Forbidden("every task requires an explicit owner", "owner_required")
            self._validate_action_sources(connection, workspace_id, run, selected, source, allow_human=True)
            results = []
            for index, action in enumerate(snapshot["actions"]):
                if action["item_id"] not in snapshot["selected_item_ids"]:
                    continue
                relation = self._source_relations(connection, workspace_id, run, source, [action], target)[action["item_id"]]
                source_id = relation["source_action_id"]
                identity_key = relation.get("human_action_id") or source_id
                aliases = self._review_merge_aliases(connection, workspace_id, run, source, action)
                alias_tasks = {alias: row[0] for alias in aliases for row in connection.execute(
                    "SELECT task_id FROM source_task_links WHERE workspace_id=? AND source_action_id=? AND execution_target=?",
                    (workspace_id, alias, target))}
                if relation["status"] == "already_created":
                    if aliases and (set(alias_tasks) != aliases or any(task_id != relation["task_id"] for task_id in alias_tasks.values())):
                        results.append({"item_id": action["item_id"], "status": "possible_duplicate", "task_id": None,
                            "candidate_task_ids": sorted({relation["task_id"], *alias_tasks.values()}),
                            "reason": "human_merge_requires_existing_task_review", "already_created": False})
                        continue
                    existing = connection.execute("SELECT * FROM tasks WHERE workspace_id=? AND task_id=?", (workspace_id, relation["task_id"])).fetchone()
                    result = self._task_result(connection, existing)
                    result["already_created"] = True
                    result["differences"] = relation["differences"]
                    results.append(result)
                    continue
                if relation["status"] == "possible_duplicate" or identity_key is None:
                    results.append({"item_id": action["item_id"], **relation, "status": "possible_duplicate", "task_id": None, "already_created": False})
                    continue
                existing_aliases = list(alias_tasks.values())
                if existing_aliases:
                    # A human merge cannot silently rewrite an existing task.
                    results.append({"item_id": action["item_id"], "status": "possible_duplicate",
                                    "candidate_task_ids": sorted(set(existing_aliases)), "task_id": None, "already_created": False})
                    continue
                condition = action.get("condition")
                state = "blocked_condition" if condition and action.get("condition_status", "unknown") not in {"fulfilled", "waived_by_human"} else "open"
                task_id = f"t_{uuid4().hex}"
                metadata = {"item_id": action["item_id"], "source_action_id": source_id,
                    "source_revision": source["source_revision"], "source_anchors": relation["source_anchors"],
                    "identity_origin": relation["identity_origin"],
                    "human_action_id": relation.get("human_action_id"),
                    "identity_confirmation_event_id": relation.get("identity_confirmation_event_id"),
                    "candidate_source_action_id": relation.get("candidate_source_action_id"),
                    "duplicate_resolution": action.get("duplicate_resolution", "unresolved"),
                    "proposal_revision": row["revision"], "execution_target": target,
                    "field_support": action.get("field_support", {}), "condition": condition,
                    "condition_status": action.get("condition_status", "unknown"), "approved_by": actor_id,
                    "already_created": False}
                connection.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?)", (task_id, workspace_id, run_id, proposal_hash, index, action["title"], action["owner"], action.get("due_date"), serialize(action["citations"]), state, now()))
                connection.execute("INSERT INTO task_metadata VALUES(?,?)", (task_id, serialize(metadata)))
                connection.execute("INSERT INTO source_task_links VALUES(?,?,?,?)", (workspace_id, identity_key, target, task_id))
                for alias in aliases - {identity_key}:
                    connection.execute("INSERT INTO source_task_links VALUES(?,?,?,?)", (workspace_id, alias, target, task_id))
                results.append(self._task_result(connection, connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()))
            connection.execute("UPDATE proposal_revisions SET status='executed',executed_at=?,execution_result=? WHERE workspace_id=? AND run_id=? AND revision=?", (now(), serialize(results), workspace_id, run_id, row["revision"]))
            connection.execute("UPDATE proposals SET status='executed',executed_at=? WHERE workspace_id=? AND run_id=?", (now(), workspace_id, run_id))
            self._refactor_event(connection, workspace_id, run_id, "proposal_execution_committed", {"revision": row["revision"], "task_ids": [item["task_id"] for item in results if item.get("task_id")], "created": sum(not item.get("already_created") and item.get("task_id") is not None for item in results)})
            return results
