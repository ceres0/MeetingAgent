"""SQLite business state with scoped access and idempotent, atomic local effects.

Every operation owns its connection. A database transaction covers a proposal's
task inserts and executed marker; LangGraph checkpoints are a separate database.

Unknown meeting dates use an empty-string sentinel in the existing NOT NULL
column so old databases need no table rebuild. All public meeting results decode
that sentinel to None; known dates remain ISO strings. No date is inferred.
"""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import local
from typing import Any
from uuid import uuid4

from meeting_agent.retrieval import chunk_transcript
from meeting_agent.schemas import Action, Chunk, MeetingInput, RunRequest, TranscriptSegment


class NotFound(Exception):
    """The requested resource does not exist in this workspace."""

    code = "not_found"


class Conflict(Exception):
    """An immutable payload, approval, or idempotency key conflicts."""

    def __init__(self, message: str, code: str = "conflict"):
        super().__init__(message)
        self.code = code


class Forbidden(Exception):
    """The requested effect is not authorized by the business state."""

    def __init__(self, message: str, code: str = "forbidden"):
        super().__init__(message)
        self.code = code


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    meeting_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
    title TEXT NOT NULL, meeting_date TEXT NOT NULL, transcript TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL, text TEXT NOT NULL,
    line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
    char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
    UNIQUE(workspace_id, meeting_id, ordinal),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS meeting_metadata (
    workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, segments TEXT NOT NULL,
    PRIMARY KEY(workspace_id, meeting_id),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS external_imports (
    workspace_id TEXT NOT NULL, source_key TEXT NOT NULL,
    meeting_id TEXT NOT NULL, input_hash TEXT NOT NULL,
    PRIMARY KEY(workspace_id, source_key),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    question TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('qa', 'actions')),
    idempotency_key TEXT NOT NULL, input_hash TEXT NOT NULL,
    status TEXT NOT NULL, result TEXT, error TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    UNIQUE(workspace_id, run_id), UNIQUE(workspace_id, idempotency_key),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE IF NOT EXISTS run_metadata (
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, retrieval_filters TEXT NOT NULL,
    PRIMARY KEY(workspace_id, run_id),
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
    event TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
CREATE INDEX IF NOT EXISTS events_scope_run ON events(workspace_id, run_id, event_id);
CREATE TABLE IF NOT EXISTS proposals (
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, proposal_hash TEXT NOT NULL,
    actions TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','executed')),
    decision TEXT CHECK(decision IN ('approve','reject')), created_at TEXT NOT NULL,
    decided_at TEXT, executed_at TEXT,
    PRIMARY KEY(workspace_id, run_id),
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
    proposal_hash TEXT NOT NULL, action_index INTEGER NOT NULL,
    title TEXT NOT NULL, owner TEXT NOT NULL, due_date TEXT, citations TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL,
    UNIQUE(workspace_id, run_id, action_index),
    FOREIGN KEY(workspace_id, run_id) REFERENCES proposals(workspace_id, run_id)
);
"""


from meeting_agent.product_store import PRODUCT_SCHEMA, ProductStoreMixin  # noqa: E402
from meeting_agent.refactor_storage import REFACTOR_SCHEMA, RefactorStoreMixin  # noqa: E402
from meeting_agent.review_packets import REVIEW_PACKET_SCHEMA, ReviewPacketMixin  # noqa: E402


class Store(ReviewPacketMixin, ProductStoreMixin, RefactorStoreMixin):
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._transaction = local()
        self._anchor: sqlite3.Connection | None = None
        self._uri = self.path == ":memory:"
        if self._uri:
            self.path = f"file:meeting_agent_{uuid4().hex}?mode=memory&cache=shared"
            self._anchor = self._connect()
        else:
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            self.path = str(Path(self.path).expanduser())
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(_SCHEMA)
            connection.executescript(REFACTOR_SCHEMA)
            connection.executescript(PRODUCT_SCHEMA)
            connection.executescript(REVIEW_PACKET_SCHEMA)
        # Re-entrant additive backfill: old text stays addressable even if an
        # external legacy writer later changes the live meeting row.
        with self._connection(write=True) as connection:
            for row in connection.execute("SELECT workspace_id,meeting_id FROM meetings").fetchall():
                self._source_snapshot(connection, row["workspace_id"], row["meeting_id"])
            for row in connection.execute("SELECT workspace_id,run_id,meeting_id FROM runs").fetchall():
                source = self._source_snapshot(connection, row["workspace_id"], row["meeting_id"])
                connection.execute("INSERT OR IGNORE INTO legacy_run_sources VALUES(?,?,?)", (
                    row["workspace_id"], row["run_id"], source["source_revision"],
                ))

    def close(self) -> None:
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None, uri=self._uri)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @contextmanager
    def atomic(self):
        """Compose synchronous store operations under a single SQLite write lock.

        Only the current thread borrows this connection. An exception from a
        nested operation invalidates the entire transaction, even if caught.
        """
        if getattr(self._transaction, "db", None) is not None:
            raise RuntimeError("an atomic operation is already active")
        with self._connection(write=True) as db:
            self._transaction.db = db
            self._transaction.failed = False
            try:
                yield db
                if self._transaction.failed:
                    raise RuntimeError("nested store operation failed")
            finally:
                del self._transaction.db, self._transaction.failed

    @contextmanager
    def _connection(self, *, write: bool = False):
        borrowed = getattr(self._transaction, "db", None)
        if borrowed is not None:
            try:
                yield borrowed
            except BaseException:
                self._transaction.failed = True
                raise
            return
        connection = self._connect()
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            if write:
                connection.commit()
        except BaseException:
            if write:
                connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _require(connection: sqlite3.Connection, table: str, workspace_id: str, resource_id: str):
        # Identifiers come exclusively from this private allow-list, never users.
        id_column = {"meetings": "meeting_id", "runs": "run_id", "proposals": "run_id"}[table]
        row = connection.execute(
            f"SELECT * FROM {table} WHERE workspace_id=? AND {id_column}=?",
            (workspace_id, resource_id),
        ).fetchone()
        if row is None:
            raise NotFound(f"{table.rstrip('s')} not found")
        return row

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        data = dict(row)
        if data.get("meeting_date") == "":
            data["meeting_date"] = None
        for field in ("result", "error", "data", "actions", "citations"):
            if field in data and data[field] is not None:
                data[field] = json.loads(data[field])
        if "event_id" in data:
            data["id"] = data["event_id"]
        return data

    @staticmethod
    def _meeting_segments(connection: sqlite3.Connection, workspace_id: str,
                          meeting_id: str) -> list[TranscriptSegment]:
        row = connection.execute(
            "SELECT segments FROM meeting_metadata WHERE workspace_id=? AND meeting_id=?",
            (workspace_id, meeting_id),
        ).fetchone()
        return [] if row is None else [
            TranscriptSegment.model_validate(value) for value in json.loads(row["segments"])
        ]

    def _meeting_result(self, connection: sqlite3.Connection, row: sqlite3.Row) -> dict:
        data = self._decode(row)
        data["segments"] = [segment.model_dump(mode="json") for segment in self._meeting_segments(
            connection, row["workspace_id"], row["meeting_id"],
        )]
        context = connection.execute(
            "SELECT meeting_timezone FROM meeting_context WHERE workspace_id=? AND meeting_id=?",
            (row["workspace_id"], row["meeting_id"]),
        ).fetchone()
        data["meeting_timezone"] = None if context is None else context["meeting_timezone"]
        data["source_revision"] = self._source_digest(data)
        return data

    def _run_result(self, connection: sqlite3.Connection, row: sqlite3.Row) -> dict:
        data = self._decode(row)
        metadata = connection.execute(
            "SELECT retrieval_filters FROM run_metadata WHERE workspace_id=? AND run_id=?",
            (row["workspace_id"], row["run_id"]),
        ).fetchone()
        data["retrieval_filters"] = None if metadata is None else json.loads(metadata["retrieval_filters"])
        refactor = connection.execute(
            "SELECT metadata FROM refactor_runs WHERE workspace_id=? AND run_id=?",
            (row["workspace_id"], row["run_id"]),
        ).fetchone()
        if refactor is not None:
            data.update(json.loads(refactor["metadata"]))
        if connection.execute("SELECT 1 FROM refactor_run_intents WHERE workspace_id=? AND run_id=?", (row["workspace_id"], row["run_id"])).fetchone():
            data["refactor_intent"] = True
        return data

    def _insert_meeting(self, connection: sqlite3.Connection,
                        workspace_id: str, meeting: MeetingInput) -> dict:
        """Insert meeting and chunks inside the caller's active write transaction."""
        meeting_id = f"m_{uuid4().hex}"
        chunks = chunk_transcript(meeting_id, meeting.transcript)
        connection.execute(
            "INSERT INTO meetings VALUES (?, ?, ?, ?, ?, ?)",
            (meeting_id, workspace_id, meeting.title,
             meeting.meeting_date.isoformat() if meeting.meeting_date is not None else "",
             meeting.transcript, _now()),
        )
        connection.executemany(
            "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(chunk.chunk_id, workspace_id, meeting_id, chunk.ordinal, chunk.text,
              chunk.line_start, chunk.line_end, chunk.char_start, chunk.char_end) for chunk in chunks],
        )
        if meeting.segments:
            connection.execute(
                "INSERT INTO meeting_metadata(workspace_id,meeting_id,segments) VALUES (?,?,?)",
                (workspace_id, meeting_id, _json([
                    segment.model_dump(mode="json") for segment in meeting.segments
                ])),
            )
        if meeting.meeting_timezone is not None:
            connection.execute("INSERT INTO meeting_context VALUES(?,?,?)", (
                workspace_id, meeting_id, meeting.meeting_timezone,
            ))
        return self._meeting_result(
            connection, self._require(connection, "meetings", workspace_id, meeting_id),
        )

    def create_meeting(self, workspace_id: str, meeting: MeetingInput) -> dict:
        with self._connection(write=True) as connection:
            return self._insert_meeting(connection, workspace_id, meeting)

    def import_meeting(self, workspace_id: str, source_key: str,
                       meeting: MeetingInput) -> tuple[dict, bool]:
        """Atomically import an immutable source record, scoped to its workspace.

        Replaying the same key and complete validated input returns the original
        meeting and False. A changed payload conflicts, without writing anything.
        Meeting, chunks, and source mapping commit together, including on retries
        from a different process; the mapping never points to a partial import.
        """
        # Empty optional metadata preserves hashes written by older releases.
        payload = meeting.model_dump(mode="json")
        if not meeting.segments:
            payload.pop("segments")
        if meeting.meeting_timezone is None:
            payload.pop("meeting_timezone", None)
        digest = _hash(payload)
        with self._connection(write=True) as connection:
            existing = connection.execute(
                "SELECT meeting_id, input_hash FROM external_imports WHERE workspace_id=? AND source_key=?",
                (workspace_id, source_key),
            ).fetchone()
            if existing is not None:
                if existing["input_hash"] != digest:
                    raise Conflict("source key already used with a different meeting")
                return self._meeting_result(connection, self._require(
                    connection, "meetings", workspace_id, existing["meeting_id"],
                )), False
            saved = self._insert_meeting(connection, workspace_id, meeting)
            connection.execute(
                "INSERT INTO external_imports(workspace_id, source_key, meeting_id, input_hash) VALUES (?, ?, ?, ?)",
                (workspace_id, source_key, saved["meeting_id"], digest),
            )
            return saved, True

    def get_meeting(self, workspace_id: str, meeting_id: str) -> dict:
        with self._connection() as connection:
            return self._meeting_result(
                connection, self._require(connection, "meetings", workspace_id, meeting_id),
            )

    def list_meetings(self, workspace_id: str) -> list[dict]:
        with self._connection() as connection:
            return [self._decode(row) for row in connection.execute(
                "SELECT meeting_id,workspace_id,title,meeting_date,created_at FROM meetings WHERE workspace_id=? ORDER BY created_at,meeting_id", (workspace_id,),
            )]

    def get_chunks(self, workspace_id: str, meeting_id: str) -> list[Chunk]:
        with self._connection() as connection:
            self._require(connection, "meetings", workspace_id, meeting_id)
            segments = self._meeting_segments(connection, workspace_id, meeting_id)
            chunks = []
            for row in connection.execute(
                "SELECT * FROM chunks WHERE workspace_id=? AND meeting_id=? ORDER BY ordinal",
                (workspace_id, meeting_id),
            ):
                # Keep the original chunk table and citation offsets untouched.
                chunk = Chunk.model_validate({key: row[key] for key in row.keys()
                                              if key in Chunk.model_fields})
                annotations = [segment.model_copy(update={
                    "char_start": max(segment.char_start, chunk.char_start),
                    "char_end": min(segment.char_end, chunk.char_end),
                }) for segment in segments
                    if segment.char_start < chunk.char_end and segment.char_end > chunk.char_start]
                speakers = list(dict.fromkeys(segment.speaker for segment in annotations if segment.speaker))
                topics = {segment.topic for segment in annotations if segment.topic}
                starts = [segment.timestamp_start for segment in annotations if segment.timestamp_start is not None]
                ends = [segment.timestamp_end for segment in annotations if segment.timestamp_end is not None]
                chunks.append(chunk.model_copy(update={
                    "segments": annotations,
                    "speakers": speakers,
                    "speaker": speakers[0] if len(speakers) == 1 else None,
                    "topic": next(iter(topics)) if len(topics) == 1 else None,
                    "timestamp_start": min(starts) if starts else None,
                    "timestamp_end": max(ends) if ends else None,
                }))
            return chunks

    def create_run(self, workspace_id: str, request: RunRequest, *, refactor_intent: bool = False) -> tuple[dict, bool]:
        payload = request.model_dump(mode="json", exclude={"idempotency_key"})
        if request.retrieval_filters is None:
            payload.pop("retrieval_filters")
        for name in set(payload) - {"meeting_id", "question", "mode", "retrieval_filters"}:
            if payload[name] == type(request).model_fields[name].default:
                payload.pop(name)
        digest = _hash(payload)
        with self._connection(write=True) as connection:
            existing = connection.execute(
                "SELECT * FROM runs WHERE workspace_id=? AND idempotency_key=?",
                (workspace_id, request.idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["input_hash"] != digest:
                    raise Conflict("idempotency key already used with a different request")
                return self._run_result(connection, existing), False
            self._require(connection, "meetings", workspace_id, request.meeting_id)
            run_id, now = f"r_{uuid4().hex}", _now()
            connection.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, workspace_id, request.meeting_id, request.question, request.mode,
                 request.idempotency_key, digest, "pending", None, None, now, now),
            )
            source = self._source_snapshot(connection, workspace_id, request.meeting_id)
            connection.execute("INSERT INTO legacy_run_sources VALUES(?,?,?)", (
                workspace_id, run_id, source["source_revision"],
            ))
            if refactor_intent:
                connection.execute("INSERT INTO refactor_run_intents VALUES(?,?)", (workspace_id, run_id))
            if request.retrieval_filters is not None:
                connection.execute(
                    "INSERT INTO run_metadata(workspace_id,run_id,retrieval_filters) VALUES (?,?,?)",
                    (workspace_id, run_id, _json(request.retrieval_filters.model_dump(mode="json"))),
                )
            return self._run_result(
                connection, self._require(connection, "runs", workspace_id, run_id),
            ), True

    def get_run(self, workspace_id: str, run_id: str) -> dict:
        with self._connection() as connection:
            return self._run_result(
                connection, self._require(connection, "runs", workspace_id, run_id),
            )

    def update_run(self, workspace_id: str, run_id: str, **fields) -> dict:
        if fields.keys() - {"status", "result", "error"}:
            raise ValueError("only status, result, and error may be updated")
        values = {key: _json(value) if key in {"result", "error"} and value is not None else value
                  for key, value in fields.items()}
        values["updated_at"] = _now()
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            connection.execute(
                "UPDATE runs SET " + ",".join(f"{key}=?" for key in values) + " WHERE workspace_id=? AND run_id=?",
                (*values.values(), workspace_id, run_id),
            )
            return self._run_result(
                connection, self._require(connection, "runs", workspace_id, run_id),
            )

    def append_event(self, workspace_id: str, run_id: str, event: str, data: dict) -> dict:
        with self._connection(write=True) as connection:
            self._require(connection, "runs", workspace_id, run_id)
            cursor = connection.execute(
                "INSERT INTO events(workspace_id,run_id,event,data,created_at) VALUES(?,?,?,?,?)",
                (workspace_id, run_id, event, _json(data), _now()),
            )
            return self._decode(connection.execute("SELECT * FROM events WHERE event_id=?", (cursor.lastrowid,)).fetchone())

    def list_events(self, workspace_id: str, run_id: str, after: int = 0) -> list[dict]:
        with self._connection() as connection:
            self._require(connection, "runs", workspace_id, run_id)
            return [self._decode(row) for row in connection.execute(
                "SELECT * FROM events WHERE workspace_id=? AND run_id=? AND event_id>? ORDER BY event_id",
                (workspace_id, run_id, after),
            )]

    def save_proposal(self, workspace_id: str, run_id: str, actions: list[dict]) -> dict:
        # Preserve the pre-refactor hash schema for legacy runs and approvals.
        canonical_actions = []
        for value in actions:
            action = Action.model_validate(value)
            canonical_actions.append({"title": action.title, "owner": action.owner,
                "due_date": action.due_date, "citations": [
                    {"chunk_id": cite.chunk_id, "quote": cite.quote} for cite in action.citations
                ]})
        digest = _hash(canonical_actions)
        with self._connection(write=True) as connection:
            run = self._require(connection, "runs", workspace_id, run_id)
            self._assert_legacy_path(connection, workspace_id, run_id)
            if run["mode"] != "actions":
                raise Forbidden("qa runs cannot create action proposals")
            existing = connection.execute(
                "SELECT * FROM proposals WHERE workspace_id=? AND run_id=?", (workspace_id, run_id),
            ).fetchone()
            if existing is not None:
                if existing["proposal_hash"] != digest:
                    raise Conflict("proposal content is immutable")
                return self._decode(existing)
            connection.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?)",
                (workspace_id, run_id, digest, _json(canonical_actions), "pending", None, _now(), None, None),
            )
            return self._decode(self._require(connection, "proposals", workspace_id, run_id))

    def get_proposal(self, workspace_id: str, run_id: str) -> dict | None:
        with self._connection() as connection:
            self._require(connection, "runs", workspace_id, run_id)
            revision = self._current_revision(connection, workspace_id, run_id)
            if revision is not None:
                return self._revision_result(connection, revision)
            row = connection.execute(
                "SELECT * FROM proposals WHERE workspace_id=? AND run_id=?", (workspace_id, run_id),
            ).fetchone()
            return None if row is None else self._decode(row)

    def decide_proposal(self, workspace_id: str, run_id: str, proposal_hash: str, decision: str,
                        *, actor_id: str | None = None, revision: int | None = None,
                        execution_target: str = "local_tasks") -> dict:
        if self._has_versioned_proposal(workspace_id, run_id):
            return self._decide_version(workspace_id, run_id, proposal_hash, decision,
                                        actor_id, revision, execution_target)
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        with self._connection(write=True) as connection:
            proposal = self._require(connection, "proposals", workspace_id, run_id)
            self._assert_legacy_path(connection, workspace_id, run_id)
            self._assert_legacy_source(connection, workspace_id, run_id)
            if proposal["proposal_hash"] != proposal_hash:
                raise Conflict("proposal hash does not match reviewed content")
            if proposal["decision"] is not None:
                if proposal["decision"] != decision:
                    raise Conflict("proposal decision cannot be reversed")
                return self._decode(proposal)
            connection.execute(
                "UPDATE proposals SET status=?,decision=?,decided_at=? WHERE workspace_id=? AND run_id=?",
                ("approved" if decision == "approve" else "rejected", decision, _now(), workspace_id, run_id),
            )
            return self._decode(self._require(connection, "proposals", workspace_id, run_id))

    def execute_proposal(self, workspace_id: str, run_id: str, proposal_hash: str,
                         *, actor_id: str | None = None, revision: int | None = None,
                         execution_target: str = "local_tasks", authorized: bool = True) -> list[dict]:
        if self._has_versioned_proposal(workspace_id, run_id):
            return self._execute_version(workspace_id, run_id, proposal_hash, actor_id,
                                         revision, execution_target, authorized)
        with self._connection(write=True) as connection:
            proposal = self._require(connection, "proposals", workspace_id, run_id)
            self._assert_legacy_path(connection, workspace_id, run_id)
            self._assert_legacy_source(connection, workspace_id, run_id)
            if proposal["proposal_hash"] != proposal_hash:
                raise Conflict("proposal hash does not match reviewed content")
            if proposal["status"] not in {"approved", "executed"}:
                raise Forbidden("only approved proposals may execute")
            run = self._require(connection, "runs", workspace_id, run_id)
            if run["mode"] != "actions":
                raise Forbidden("qa runs cannot execute actions")
            if proposal["status"] == "approved":
                actions = json.loads(proposal["actions"])
                if any(not action.get("owner") for action in actions):
                    raise Forbidden("every task requires an explicit owner")
                for index, action in enumerate(actions):
                    connection.execute(
                        "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (f"t_{uuid4().hex}", workspace_id, run_id, proposal_hash, index,
                         action["title"], action["owner"], action.get("due_date"),
                         _json(action["citations"]), "open", _now()),
                    )
                connection.execute(
                    "UPDATE proposals SET status='executed',executed_at=? WHERE workspace_id=? AND run_id=?",
                    (_now(), workspace_id, run_id),
                )
            return [self._decode(row) for row in connection.execute(
                "SELECT * FROM tasks WHERE workspace_id=? AND run_id=? ORDER BY action_index",
                (workspace_id, run_id),
            )]

    def list_tasks(self, workspace_id: str) -> list[dict]:
        with self._connection() as connection:
            return [self._task_result(connection, row) for row in connection.execute(
                "SELECT * FROM tasks WHERE workspace_id=? ORDER BY created_at,task_id", (workspace_id,),
            )]
