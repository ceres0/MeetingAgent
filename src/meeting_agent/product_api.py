"""User-facing workbench APIs layered over the existing scoped workflow."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from meeting_agent.producer import RequirementsPatch
from meeting_agent.schemas import MeetingInput, StrictModel
from meeting_agent.storage import NotFound, _now

SHARES_SCHEMA = """
CREATE TABLE IF NOT EXISTS project_share_links (
 share_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
 token_hash TEXT UNIQUE NOT NULL, expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL,
 FOREIGN KEY(workspace_id,project_id) REFERENCES projects(workspace_id,project_id)
);
"""


class ProjectInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)


class MemberInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    feishu_open_id: str | None = Field(default=None, max_length=200)


class MemberPatch(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    feishu_open_id: str | None = Field(default=None, max_length=200)


class ImportInput(MeetingInput):
    project_id: str | None = Field(default=None, max_length=128)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class JobInput(StrictModel):
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class QuestionInput(JobInput):
    question: str = Field(min_length=1, max_length=2000)


class RevisionPreviewInput(StrictModel):
    base_revision: int = Field(ge=1)
    requirements: RequirementsPatch


class JobRevisionInput(RevisionPreviewInput):
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class TaskUpdate(StrictModel):
    base_version: int = Field(ge=1)
    patch: dict = Field(min_length=1, max_length=8)
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class DecisionInput(StrictModel):
    meeting_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=10000)
    supersedes_id: str | None = Field(default=None, max_length=128)


class TaskLinkInput(StrictModel):
    task_id: str = Field(min_length=1, max_length=128)
    related_task_id: str = Field(min_length=1, max_length=128)
    relation: str = Field(pattern="^(followup|duplicate)$")
    reason: str = Field(min_length=1, max_length=2000)


class ShareInput(StrictModel):
    expires_in_days: int = Field(default=7, ge=1, le=30)


class DeliveryInput(StrictModel):
    expected_version: int = Field(ge=1)
    expected_payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReconcileInput(StrictModel):
    task_guid: str = Field(min_length=1, max_length=128)


def _call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ValueError:
        raise HTTPException(422, detail="INVALID_PRODUCT_INPUT") from None


def meeting_runs(store, workspace_id, meeting_id):
    store.get_meeting(workspace_id, meeting_id)
    with store._connection() as db:
        return [store._decode(row) for row in db.execute(
            "SELECT * FROM runs WHERE workspace_id=? AND meeting_id=? ORDER BY created_at DESC,rowid DESC",
            (workspace_id, meeting_id),
        )]


def meeting_project(store, workspace_id, meeting_id):
    with store._connection() as db:
        row = db.execute("SELECT project_id FROM meeting_projects WHERE workspace_id=? AND meeting_id=?", (workspace_id, meeting_id)).fetchone()
        return row[0] if row else None


def _public_task(task):
    return {key: task.get(key) for key in (
        "task_id", "meeting_id", "title", "owner", "due_date", "status", "version", "blocked_reason", "citations",
    )}


def install_product_routes(app, settings, workspace):
    router = APIRouter(prefix="/v1/product", tags=["Workbench"])

    @router.get("/config")
    def config(request: Request, scope: str = Depends(workspace)):
        from meeting_agent.provider import FakeModel
        fake = isinstance(request.app.state.workflow.model, FakeModel)
        return {"fake": fake, "provider": "fake" if fake else settings.provider,
                "api_key_required": bool(settings.api_tokens), "feishu": request.app.state.feishu.status(),
                "workspace_id": scope, "sharing": "read_only_capability_links",
                "strict_supported": fake or settings.provider in {"mimo", "deepseek"}}

    @router.get("/projects")
    def projects(request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.list_projects(scope)

    @router.post("/projects", status_code=201)
    def create_project(payload: ProjectInput, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.create_project, scope, **payload.model_dump(), actor_id=request.state.actor_id)

    @router.get("/projects/{project_id}")
    def project(project_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.get_project(scope, project_id)

    @router.post("/projects/{project_id}/members", status_code=201)
    def add_member(project_id: str, payload: MemberInput, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.add_project_member, scope, project_id, **payload.model_dump())

    @router.patch("/projects/{project_id}/members/{member_id}")
    def edit_member(project_id: str, member_id: str, payload: MemberPatch, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.update_project_member, scope, project_id, member_id, payload.model_dump(exclude_unset=True))

    @router.put("/projects/{project_id}/meetings/{meeting_id}")
    def attach(project_id: str, meeting_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.attach_meeting(scope, project_id, meeting_id)

    @router.get("/projects/{project_id}/agenda")
    def agenda(project_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.project_agenda(scope, project_id)

    @router.post("/projects/{project_id}/decisions", status_code=201)
    def decision(project_id: str, payload: DecisionInput, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.record_decision, scope, project_id, **payload.model_dump(), actor_id=request.state.actor_id)

    @router.post("/projects/{project_id}/task-links", status_code=201)
    def link_tasks(project_id: str, payload: TaskLinkInput, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.link_project_tasks, scope, project_id, **payload.model_dump(), actor_id=request.state.actor_id)

    @router.get("/meetings")
    def meetings(request: Request, project_id: str | None = None, scope: str = Depends(workspace)):
        store = request.app.state.store
        if project_id:
            store.get_project(scope, project_id)
        results = []
        for item in reversed(store.list_meetings(scope)):
            current_project = meeting_project(store, scope, item["meeting_id"])
            if project_id and current_project != project_id:
                continue
            runs = meeting_runs(store, scope, item["meeting_id"])
            latest = next((run for run in runs if run["mode"] == "actions"), None)
            jobs = request.app.state.product_jobs.list(scope, item["meeting_id"])
            latest_job = next((job for job in jobs if job["kind"] == "analysis"), jobs[0] if jobs else None)
            if latest_job and latest_job["kind"] == "analysis":
                latest = latest_job.get("run")
            results.append({**item, "project_id": current_project, "latest_run": latest,
                            "latest_job": latest_job, "delivery": latest_job.get("delivery") if latest_job else None})
        return results

    @router.post("/meetings", status_code=201)
    def import_meeting(payload: ImportInput, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        if payload.project_id:
            store.get_project(scope, payload.project_id)
        raw = payload.model_dump(exclude={"project_id", "idempotency_key"})
        meeting, _ = store.import_meeting(scope, "web:" + payload.idempotency_key, MeetingInput.model_validate(raw))
        if payload.project_id:
            store.attach_meeting(scope, payload.project_id, meeting["meeting_id"])
        return {**meeting, "project_id": payload.project_id}

    @router.get("/meetings/{meeting_id}/overview")
    def overview(meeting_id: str, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        meeting = store.get_meeting(scope, meeting_id)
        runs = meeting_runs(store, scope, meeting_id)
        latest = next((run for run in runs if run["mode"] == "actions"), None)
        summary = next((run for run in runs if run["mode"] == "qa" and run["idempotency_key"].endswith(":summary")), None)
        project_id = meeting_project(store, scope, meeting_id)
        proposal = store.get_proposal(scope, latest["run_id"]) if latest else None
        jobs = request.app.state.product_jobs.list(scope, meeting_id)
        analysis = next((job for job in jobs if job["kind"] == "analysis"), None)
        if analysis:
            # A revised analysis may reference an older unchanged run. Row
            # creation order alone cannot identify its current deliverables.
            latest, summary = analysis.get("run"), analysis.get("summary_run")
            proposal = store.get_proposal(scope, latest["run_id"]) if latest else None
        agenda = store.project_agenda(scope, project_id) if project_id else {}
        return {"meeting": meeting, "runs": runs, "latest_run": latest, "proposal": proposal,
                "summary": summary, "project_id": project_id, "jobs": jobs,
                "decisions": [row for row in agenda.get("decisions", []) if row.get("meeting_id") == meeting_id]}

    @router.post("/meetings/{meeting_id}/analyze", status_code=202)
    def analyze(meeting_id: str, payload: JobInput, request: Request, scope: str = Depends(workspace)):
        return request.app.state.product_jobs.start(scope, meeting_id, "analysis", "", payload.idempotency_key)

    @router.post("/meetings/{meeting_id}/questions", status_code=202)
    def question(meeting_id: str, payload: QuestionInput, request: Request, scope: str = Depends(workspace)):
        return request.app.state.product_jobs.start(scope, meeting_id, "question", payload.question, payload.idempotency_key)

    @router.get("/jobs/{job_id}")
    def job(job_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.product_jobs.get(scope, job_id)

    @router.post("/jobs/{job_id}/retry", status_code=202)
    def retry_job(job_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.product_jobs.retry(scope, job_id)

    @router.post("/jobs/{job_id}/revision-preview")
    def preview_revision(job_id: str, payload: RevisionPreviewInput, request: Request,
                         scope: str = Depends(workspace)):
        return _call(request.app.state.product_jobs.revision_preview, scope, job_id,
                     payload.base_revision, payload.requirements.model_dump(exclude_unset=True))

    @router.post("/jobs/{job_id}/revisions", status_code=202)
    def revise_job(job_id: str, payload: JobRevisionInput, request: Request,
                   scope: str = Depends(workspace)):
        return _call(request.app.state.product_jobs.revise, scope, job_id, payload.base_revision,
                     payload.requirements.model_dump(exclude_unset=True), payload.reason, payload.idempotency_key)

    @router.get("/tasks")
    def tasks(request: Request, project_id: str | None = None, meeting_id: str | None = None, scope: str = Depends(workspace)):
        return request.app.state.store.list_product_tasks(scope, project_id=project_id, meeting_id=meeting_id)

    @router.get("/tasks/{task_id}")
    def task(task_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.get_product_task(scope, task_id)

    @router.patch("/tasks/{task_id}")
    def update_task(task_id: str, payload: TaskUpdate, request: Request, scope: str = Depends(workspace)):
        return _call(request.app.state.store.update_task_progress, scope, task_id, **payload.model_dump(), actor_id=request.state.actor_id)

    @router.get("/integrations/feishu/status")
    def feishu_status(request: Request, scope: str = Depends(workspace)):
        return request.app.state.feishu.status()

    @router.post("/tasks/{task_id}/delivery/preview")
    def preview_delivery(task_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.feishu.preview(scope, task_id)

    @router.post("/tasks/{task_id}/delivery")
    def deliver(task_id: str, payload: DeliveryInput, request: Request, scope: str = Depends(workspace)):
        return request.app.state.feishu.deliver(scope, task_id, actor_id=request.state.actor_id, **payload.model_dump())

    @router.get("/tasks/{task_id}/delivery")
    def delivery(task_id: str, request: Request, scope: str = Depends(workspace)):
        request.app.state.store.get_product_task(scope, task_id)
        return request.app.state.feishu.get_delivery(scope, task_id)

    @router.post("/tasks/{task_id}/delivery/reconcile")
    def reconcile(task_id: str, payload: ReconcileInput, request: Request, scope: str = Depends(workspace)):
        return request.app.state.feishu.reconcile(scope, task_id, payload.task_guid, actor_id=request.state.actor_id)

    @router.post("/projects/{project_id}/share-links", status_code=201)
    def create_share(project_id: str, payload: ShareInput, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        store.get_project(scope, project_id)
        token = secrets.token_urlsafe(32)
        identifier = "share_" + uuid4().hex
        expires = (datetime.now(UTC) + timedelta(days=payload.expires_in_days)).isoformat()
        with store._connection(write=True) as db:
            db.execute("INSERT INTO project_share_links VALUES(?,?,?,?,?,0,?)", (
                identifier, scope, project_id, hashlib.sha256(token.encode()).hexdigest(), expires, _now(),
            ))
        return {"share_id": identifier, "expires_at": expires,
                "url": str(request.base_url).rstrip("/") + "/share/" + token,
                "permission": "read_only", "includes": "confirmed_tasks_decisions_and_cited_excerpts"}

    @router.get("/projects/{project_id}/share-links")
    def shares(project_id: str, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        store.get_project(scope, project_id)
        with store._connection() as db:
            return [dict(row) for row in db.execute("SELECT share_id,expires_at,revoked,created_at FROM project_share_links WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC", (scope, project_id))]

    @router.delete("/projects/{project_id}/share-links/{share_id}")
    def revoke_share(project_id: str, share_id: str, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        store.get_project(scope, project_id)
        with store._connection(write=True) as db:
            result = db.execute("UPDATE project_share_links SET revoked=1 WHERE workspace_id=? AND project_id=? AND share_id=?", (scope, project_id, share_id))
            if result.rowcount != 1:
                raise NotFound("share not found")
        return {"share_id": share_id, "revoked": True}

    @app.get("/v1/shared/{token}", tags=["Read-only shared project"])
    def shared_project(token: str, request: Request):
        if not 40 <= len(token) <= 64:
            raise NotFound("share not found")
        store = request.app.state.store
        with store._connection() as db:
            row = db.execute("SELECT * FROM project_share_links WHERE token_hash=? AND revoked=0 AND expires_at>?", (hashlib.sha256(token.encode()).hexdigest(), _now())).fetchone()
        if row is None:
            raise NotFound("share not found")
        scope, project_id = row["workspace_id"], row["project_id"]
        project = store.get_project(scope, project_id)
        agenda = store.project_agenda(scope, project_id)
        tasks = [_public_task(task) for task in store.list_product_tasks(scope, project_id)]
        decisions = [{key: item.get(key) for key in ("decision_id", "meeting_id", "title", "detail", "status", "supersedes_id", "created_at")} for item in agenda["decisions"]]
        public_agenda = {key: [_public_task(task) for task in agenda[key]] for key in ("unfinished_tasks", "blocked_tasks", "overdue_tasks")}
        public_agenda.update(suggested_topics=agenda["suggested_topics"], decisions=decisions)
        return {"read_only": True, "project": {key: project[key] for key in ("project_id", "name", "description")},
                "tasks": tasks, "agenda": public_agenda, "decisions": decisions,
                "meetings": [{key: item.get(key) for key in ("meeting_id", "title", "meeting_date")} for item in project["meetings"]]}

    app.include_router(router)
