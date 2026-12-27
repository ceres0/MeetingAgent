"""Transactional ingestion and small projections shared by the studio UI and adapters."""

import json
import re

from meeting_agent.storage import Conflict, Store, _hash, _json, _now
from meeting_agent.studio.markdown_speakers import hint as speaker_hint
from meeting_agent.studio.sources import ImportRequest, Intake, SourceError, normalize
from meeting_agent.studio.written import preview_dates, preview_speakers

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_sources(
    workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, origin TEXT,
    parts TEXT NOT NULL, fingerprint TEXT NOT NULL, revision TEXT NOT NULL,
    PRIMARY KEY(workspace_id,meeting_id),
    UNIQUE(workspace_id,fingerprint),
    FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
CREATE TABLE IF NOT EXISTS studio_receipts(
    workspace_id TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
    meeting_id TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id,request_key),
    FOREIGN KEY(workspace_id,meeting_id) REFERENCES studio_sources(workspace_id,meeting_id)
);
CREATE INDEX IF NOT EXISTS studio_by_date ON meetings(workspace_id,meeting_date,created_at);
"""


def source_parts(db, workspace: str, meeting: dict) -> tuple[list[dict], str | None]:
    row = db.execute(
        "SELECT parts,origin,revision FROM studio_sources WHERE workspace_id=? AND meeting_id=?",
        (workspace, meeting["meeting_id"]),
    ).fetchone()
    if row is None:
        return [
            {"name": "历史转写", "format": "text", "start": 0, "end": len(meeting["transcript"])}
        ], None
    if row["revision"] != meeting["source_revision"]:
        raise Conflict("transcript changed", "source_revision_conflict")
    return json.loads(row["parts"]), json.loads(row["origin"])["provider"] if row[
        "origin"
    ] else None


def _identity(meeting, parts, project_id, origin):
    # Equivalent files renamed on disk refer to the same source. Boundaries are
    # significant because the clock starts anew for each recording.
    return _hash(
        {
            "meeting": meeting.model_dump(mode="json"),
            "project_id": project_id,
            "parts": [
                (p["start"], p["end"], p["pages"], p["page_count"], p["edited_pages"])
                if p.get("pages")
                else (p["start"], p["end"], p["speaker_md"])
                if p.get("speaker_md")
                else (p["start"], p["end"], p["speaker_md"])
                if p.get("speaker_md")
                else (p["start"], p["end"], p["word"])
                if p.get("word")
                else (p["start"], p["end"], p["recording"])
                if p.get("recording")
                else (p["start"], p["end"])
                for p in parts
            ],
            "origin": origin,
        }
    )


def _stored_identity(db, workspace, payload, meeting, parts, origin, current):
    """Only reuse an existing, same-format pre-1.24 source. Never create a legacy record."""

    def lookup(key):
        return db.execute(
            "SELECT meeting_id,parts FROM studio_sources WHERE workspace_id=? AND fingerprint=?",
            (workspace, key),
        ).fetchone()

    prior = lookup(current)
    if prior or not re.search(r"(?:https?|ftps?|file)\s*[:：]\s*//", meeting.transcript, re.I):
        return current, prior
    try:
        old, old_parts = normalize(payload, _old_scheme=True)
    except SourceError:
        return current, None
    if old.transcript != meeting.transcript or old_parts != parts:
        return current, None
    legacy = _identity(old, parts, payload.project_id, origin)
    prior = lookup(legacy) if legacy != current else None
    if prior and [p["format"] for p in json.loads(prior["parts"])] == [p["format"] for p in parts]:
        return legacy, prior
    return current, None


def ingest(store: Store, workspace: str, payload: Intake) -> dict:
    meeting, parts = normalize(payload)
    origin = payload.origin.model_dump() if payload.origin else None
    fingerprint = _identity(meeting, parts, payload.project_id, origin)
    preview_hash = _hash({"version": 1, "fingerprint": fingerprint, "parts": parts})
    commit = isinstance(payload, ImportRequest)
    if commit and preview_hash != payload.preview_hash:
        raise Conflict("preview is stale", "stale_preview")
    with store._connection(write=commit) as db:
        if payload.project_id:
            store._product_project(db, workspace, payload.project_id)
        fingerprint, prior = _stored_identity(
            db, workspace, payload, meeting, parts, origin, fingerprint
        )
        keys = []
        if commit:
            keys.append("import:" + _hash(payload.idempotency_key))
        if origin:
            keys.append("origin:" + _hash(origin))
        for key in keys:
            receipt = db.execute(
                "SELECT fingerprint FROM studio_receipts WHERE workspace_id=? AND request_key=?",
                (workspace, key),
            ).fetchone()
            if receipt and receipt["fingerprint"] != fingerprint:
                raise Conflict("event key reused with different content", "import_conflict")
        if not commit:
            return {
                "preview_hash": preview_hash,
                "title": meeting.title,
                "meeting_date": meeting.meeting_date,
                "meeting_timezone": meeting.meeting_timezone,
                "char_count": len(meeting.transcript),
                "segment_count": len(meeting.segments),
                "parts": parts,
                "speakers": preview_speakers(meeting, parts),
                "speaker_hints": [
                    {"part": i, **h}
                    for i, p in enumerate(payload.parts, 1)
                    if p.format == "text" and (h := speaker_hint(p.content.removeprefix("\ufeff")))
                ],
                "date_hints": [
                    {**hint, "part": i}
                    for i, p in enumerate(payload.parts, 1)
                    if (hint := preview_dates(p))
                ],
                "timed": sum(s.timestamp_start is not None for s in meeting.segments),
                "sample": meeting.transcript[:1200],
                "duplicate_id": prior[0] if prior else None,
            }
        if prior:
            meeting_id = prior["meeting_id"]
        else:
            saved = store._insert_meeting(db, workspace, meeting)
            meeting_id = saved["meeting_id"]
            db.execute(
                "INSERT INTO studio_sources VALUES(?,?,?,?,?,?)",
                (
                    workspace,
                    meeting_id,
                    _json(origin) if origin else None,
                    _json(parts),
                    fingerprint,
                    saved["source_revision"],
                ),
            )
            if payload.project_id:
                db.execute(
                    "INSERT INTO meeting_projects VALUES(?,?,?,?)",
                    (workspace, payload.project_id, meeting_id, _now()),
                )
        for key in keys:
            db.execute(
                "INSERT OR IGNORE INTO studio_receipts VALUES(?,?,?,?,?)",
                (workspace, key, fingerprint, meeting_id, _now()),
            )
        return {"meeting_id": meeting_id, "created": not prior}


def catalog(store: Store, workspace: str) -> dict:
    """Do not load transcripts, member directories, run histories or provider payloads here."""
    with store._connection() as db:
        db.execute("BEGIN")
        meetings = [
            dict(row)
            for row in db.execute(
                """SELECT m.meeting_id,m.title,NULLIF(m.meeting_date,'') AS meeting_date,m.created_at,
                      p.project_id,length(m.transcript) AS char_count,
                      coalesce(f.pinned,0) AS pinned,coalesce(f.archived,0) AS archived,
                      json_array_length(md.segments) AS segment_count
               FROM studio_meetings m LEFT JOIN meeting_projects p USING(workspace_id,meeting_id)
               LEFT JOIN studio_library_flags f USING(workspace_id,meeting_id)
               LEFT JOIN meeting_metadata md USING(workspace_id,meeting_id)
               WHERE m.workspace_id=? ORDER BY m.created_at DESC,m.meeting_id""",
                (workspace,),
            )
        ]
        projects = [
            dict(row)
            for row in db.execute(
                """SELECT project_id,name,description FROM projects
               WHERE workspace_id=? ORDER BY created_at DESC,project_id""",
                (workspace,),
            )
        ]
        tasks = task_rows(db, workspace)
    return {"meetings": meetings, "projects": projects, "tasks": tasks}


def task_rows(db, workspace, project=None, *, meeting_ids=None):
    ids = tuple(meeting_ids or ())
    if meeting_ids is not None and not ids:
        return []
    bounded = " AND r.meeting_id IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
    tasks = []
    for row in db.execute(
        """
        SELECT t.task_id,t.title,t.owner,t.status,t.due_date,t.citations,
               r.meeting_id,p.project_id,progress.current_json,m.title AS meeting_title,coalesce(progress.version,1) AS version,
               m.meeting_date,m.created_at AS meeting_created,coalesce(f.archived,0) AS archived
        FROM tasks t JOIN runs r ON r.workspace_id=t.workspace_id AND r.run_id=t.run_id
        JOIN studio_meetings m ON m.workspace_id=r.workspace_id AND m.meeting_id=r.meeting_id
        LEFT JOIN meeting_projects p ON p.workspace_id=r.workspace_id AND p.meeting_id=r.meeting_id
        LEFT JOIN task_progress progress ON progress.workspace_id=t.workspace_id AND progress.task_id=t.task_id
        LEFT JOIN studio_library_flags f ON f.workspace_id=r.workspace_id AND f.meeting_id=r.meeting_id
        WHERE t.workspace_id=? AND (? IS NULL OR p.project_id=?)"""
        + bounded
        + " ORDER BY t.created_at DESC,t.task_id",
        (workspace, project, project, *ids),
    ):
        task = dict(row)
        task["approved"] = {"title": task["title"]}
        if meeting_ids is not None:
            task["approved"]["owner"] = task["owner"]
        task["citations"] = [
            {name: c.get(name) for name in ("char_start", "char_end")}
            for c in json.loads(task["citations"])
        ]
        overlay = json.loads(task.pop("current_json") or "{}")
        task.update(
            {
                key: overlay[key]
                for key in ("title", "owner", "due_date", "status")
                if key in overlay
            }
        )
        task["condition_unresolved"] = overlay.get(
            "condition_unresolved", task["status"] == "blocked_condition"
        )
        if project is None:
            for key in (
                "archived",
                "meeting_date",
                "meeting_created",
                "condition_unresolved",
                "version",
            ):
                del task[key]
        if task["status"] == "blocked_condition":
            task["status"] = "blocked"
        tasks.append(task)
    return tasks
