"""Single-process model worker with durable, scoped receipts and no silent replays."""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from meeting_agent.storage import Conflict, NotFound, _json, _now
from meeting_agent.studio.analysis_cache import AnalysisCache
from meeting_agent.studio.comparison import compare_actions
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.generation_mode import ApprovedTool, generate, prepare
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.source_receipt import CODE, VALUE_ERRORS, SourceReceipt

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_jobs (
 job_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
 source_revision TEXT NOT NULL, content_revision INTEGER NOT NULL,
 request_key TEXT NOT NULL, input_hash TEXT NOT NULL,
 tool TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
 part INTEGER NOT NULL, max_requests INTEGER NOT NULL, result TEXT, error TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(workspace_id,request_key)
);
CREATE INDEX IF NOT EXISTS studio_recent_jobs ON studio_jobs(
 workspace_id,meeting_id,source_revision,content_revision,created_at
);
"""


def _job(row):
    info = {
        k: row[k]
        for k in (
            "job_id",
            "meeting_id",
            "tool",
            "model",
            "status",
            "part",
            "max_requests",
            "created_at",
            "updated_at",
            "error",
            "content_revision",
            "source_revision",
        )
    }
    if row["result"]:
        body = json.loads(row["result"])
        if (
            info["status"] == "failed"
            and (info["error"] == CODE or info["error"] in VALUE_ERRORS)
            and set(body) == {"review_refs"}
        ):
            info["review_refs"] = body["review_refs"]
        elif info["status"] == "completed":
            info["result"] = {**body, "job_id": row["job_id"]}
    return info


class StudioJobs:
    def __init__(self, store, gateway, verifier=None):
        self.verifier = verifier
        self.store, self.gateway = store, gateway
        self.analysis = AnalysisCache()
        with store._connection(write=True) as db:
            db.execute(
                """UPDATE studio_jobs SET status='interrupted',error='interrupted',updated_at=?
                          WHERE status IN ('queued','running')""",
                (_now(),),
            )
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="minutes")

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.analysis.clear()

    def start(self, workspace, doc, payload: ApprovedTool):
        plan = prepare(doc, payload, self.gateway, workspace, self.verifier)
        if plan.preview["preview_hash"] != payload.preview_hash:
            raise Conflict("review a new disclosure", "stale_preview")
        mid = doc["meeting_id"]
        job_id, stamp = "sj_" + uuid4().hex, _now()
        key = payload.preview_hash
        with self.store._connection(write=True) as db:
            row = db.execute(
                "SELECT * FROM studio_jobs WHERE workspace_id=? AND request_key=?",
                (workspace, payload.request_key),
            ).fetchone()
            if row:
                if row["input_hash"] != key:
                    raise Conflict("cannot reuse request key", "idempotency_conflict")
                return _job(row)
            previous = db.execute(
                """SELECT * FROM studio_jobs WHERE workspace_id=? AND input_hash=?
                   AND status IN ('queued','running','completed') ORDER BY created_at DESC LIMIT 1""",
                (workspace, key),
            ).fetchone()
            if previous:
                return _job(previous)
            active = db.execute(
                "SELECT COUNT(*) FROM studio_jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]
            if active >= 8:
                raise AgentError("queue_full")
            if mid != "sample":
                latest = db.execute(
                    "SELECT coalesce(max(revision),0) FROM studio_edits WHERE workspace_id=? AND meeting_id=?",
                    (workspace, mid),
                ).fetchone()[0]
                if latest != payload.base_revision:
                    raise Conflict("document changed", "stale_document")
            db.execute(
                "INSERT INTO studio_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    workspace,
                    mid,
                    doc["source_revision"],
                    doc["content_revision"],
                    payload.request_key,
                    key,
                    payload.tool,
                    payload.model,
                    "queued",
                    0,
                    plan.preview["max_requests"],
                    None,
                    None,
                    stamp,
                    stamp,
                ),
            )
        self.pool.submit(self._run, workspace, job_id, doc, payload, plan)
        return self.get(workspace, job_id)

    def _run(self, workspace, job_id, doc, payload, plan):
        def progress(part):
            with self.store._connection(write=True) as db:
                db.execute(
                    "UPDATE studio_jobs SET status='running',part=?,updated_at=? WHERE workspace_id=? AND job_id=?",
                    (part, _now(), workspace, job_id),
                )

        error, result, receipt = None, None, None
        try:
            if payload.tool == "ask":
                receipt = SourceReceipt(self.gateway)
            result = generate(receipt or self.gateway, doc, payload, plan, progress, self.verifier)
            if payload.tool == "minutes":
                result["differences"] = compare_actions(local_minutes(doc), result)
            if payload.tool == "ask":
                result["question"] = payload.question
            if payload.tool == "verify":
                result["draft"] = payload.draft
        except AgentError as exc:
            error = exc.code
            if error == "invalid_response" and receipt and receipt.refs:
                # Only a navigation aid for a failed request. No generated words,
                # no second model call and no promotion into the answer history.
                error, result = CODE, {"review_refs": receipt.refs}
            elif error in VALUE_ERRORS and receipt and receipt.value_refs:
                result = {"review_refs": receipt.value_refs}
        except Exception:
            # Do not write transport exceptions, prompts or transcript text to logs.
            error, result = "analysis_failed", None
        with self.store._connection(write=True) as db:
            db.execute(
                """UPDATE studio_jobs SET status=?,result=?,error=?,updated_at=?
                          WHERE workspace_id=? AND job_id=?""",
                (
                    "failed" if error else "completed",
                    _json(result) if result else None,
                    error,
                    _now(),
                    workspace,
                    job_id,
                ),
            )

    def get(self, workspace, job_id):
        with self.store._connection() as db:
            row = db.execute(
                "SELECT * FROM studio_jobs WHERE workspace_id=? AND job_id=?", (workspace, job_id)
            ).fetchone()
            if not row:
                raise NotFound()
            return _job(row)

    def current(self, workspace, doc):
        args = (workspace, doc["meeting_id"], doc["source_revision"], doc["content_revision"])
        with self.store._connection() as db:
            where = "workspace_id=? AND meeting_id=? AND source_revision=? AND content_revision=?"
            last = db.execute(
                f"""SELECT * FROM studio_jobs WHERE {where} AND tool='minutes'
                               AND status='completed' ORDER BY created_at DESC LIMIT 1""",
                args,
            ).fetchone()
            recent = db.execute(
                f"""SELECT * FROM studio_jobs WHERE {where}
                                  ORDER BY created_at DESC LIMIT 12""",
                args,
            )
            return {
                "ai_minutes": _job(last)["result"] if last else None,
                "recent_jobs": [_job(row) for row in recent],
            }
