"""Local studio REST entry points. The existing server resolves workspace and actor."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool

from meeting_agent import __version__
from meeting_agent.schemas import ExactText
from meeting_agent.storage import Conflict
from meeting_agent.studio.actions import SCHEMA as TASK_SCHEMA
from meeting_agent.studio.actions import Confirmation, Plan, confirm_tasks, preview_tasks
from meeting_agent.studio.backlog import ReviewQuery, review
from meeting_agent.studio.chapters import outline, select_section
from meeting_agent.studio.checks import check_draft
from meeting_agent.studio.continuity import SCHEMA as FLAGS_SCHEMA
from meeting_agent.studio.continuity import Agenda, Flags, Search, brief, flags, search
from meeting_agent.studio.exchange_review import SentenceRequest, review_sentence
from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.followups import SCHEMA as FOLLOWUPS_SCHEMA
from meeting_agent.studio.followups import Followup, apply_followup, followups, task_detail
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.generation_mode import ApprovedTool, ToolRequest, local_excerpts, prepare
from meeting_agent.studio.inquiry import Inquiry, investigate
from meeting_agent.studio.jobs import SCHEMA as JOB_SCHEMA
from meeting_agent.studio.library import SCHEMA as LIBRARY_SCHEMA
from meeting_agent.studio.library import catalog, ingest
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.pdf_import import PdfError, convert_pdf
from meeting_agent.studio.rewrite import MAX_CHARS, RewriteRequest, rewrite
from meeting_agent.studio.series_import import SCHEMA as COLLECTION_SCHEMA
from meeting_agent.studio.series_import import (
    Collection,
    SaveSelection,
    Selection,
    inspect_collection,
    preview_collection,
    save_collection,
)
from meeting_agent.studio.sources import ImportRequest, Intake, SourceError, normalize
from meeting_agent.studio.speech_import import MIME, SpeechError
from meeting_agent.studio.speech_packet import Mode
from meeting_agent.studio.term_edits import TermQuery, preview_terms
from meeting_agent.studio.transcript import SCHEMA as EDIT_SCHEMA
from meeting_agent.studio.transcript import (
    Correction,
    Versioned,
    check_version,
    correct,
    document,
    load_document,
    sample_input,
)
from meeting_agent.studio.word_import import MIME as WORD_MIME
from meeting_agent.studio.word_import import WordError, convert_word

SCHEMA = (
    LIBRARY_SCHEMA
    + EDIT_SCHEMA
    + TASK_SCHEMA
    + JOB_SCHEMA
    + FLAGS_SCHEMA
    + FOLLOWUPS_SCHEMA
    + COLLECTION_SCHEMA
)


class Manuscript(Versioned):
    draft: ExactText = Field(min_length=1, max_length=12_000)


class TermReview(Versioned):
    query: TermQuery
    skip: int = Field(default=0, ge=0, strict=True)


class Ask(Versioned):
    local_excerpts: StrictBool = False
    semantic: bool = False
    strict: bool = False
    chapter_start: str | None = Field(default=None, pattern=r"^t[1-9][0-9]{0,6}$")
    question: str = Field(min_length=1, max_length=1500)


def load(store, workspace, mid):
    if mid == "sample":
        packet = sample_input()
        meeting, parts = normalize(Intake(**packet))
        source = meeting.model_dump(mode="json")
        return document(
            {**source, "meeting_id": mid, "source_revision": store._source_digest(source)},
            parts,
            [],
            provider="sample",
        )
    return load_document(store, workspace, mid)


def install_studio(app, workspace):
    router = APIRouter(prefix="/v1/studio", tags=["Meeting Studio"])

    @app.exception_handler(SourceError)
    async def source_error(_request, exc):
        return JSONResponse(
            {"error": "INVALID_SOURCE", "code": exc.code, "part": exc.part, "cue": exc.cue},
            status_code=422,
        )

    @app.exception_handler(AgentError)
    async def agent_error(_request, exc):
        return JSONResponse({"error": "AGENT_ERROR", "code": exc.code}, status_code=422)

    @router.get("/library")
    def library(request: Request, scope: str = Depends(workspace)):
        info = {}
        if scope == "local" and (sample := getattr(request.app.state, "tour", None)):
            from meeting_agent.studio.tour import summary

            info["tour"] = summary(request.app.state.store, sample)
        return {
            **info,
            **catalog(request.app.state.store, scope),
            "version": __version__,
            "gateway": request.app.state.studio.gateway.info(),
            "speech": request.app.state.speech.info() if request.app.state.speech else None,
            "planner_available": request.app.state.planner is not None,
            "rewrite_limit": MAX_CHARS if request.app.state.rewriter is not None else None,
            "entailment_available": request.app.state.studio.verifier is not None,
            "semantic_available": request.app.state.semantic is not None,
            "semantic_engine": getattr(request.app.state.semantic, "engine", None),
        }

    @router.post(
        "/imports/word",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {WORD_MIME: {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def word(request: Request, _scope: str = Depends(workspace)):
        """Read one DOCX body. Return text and positions only, without saving or following links."""
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != WORD_MIME:
            return JSONResponse({"error": "INVALID_SOURCE", "code": "word_type"}, status_code=415)
        try:
            return await run_in_threadpool(convert_word, await request.body())
        except WordError as exc:
            return JSONResponse(
                {"error": "INVALID_SOURCE", "code": exc.code},
                status_code=503 if exc.code == "word_busy" else 422,
            )

    @router.post(
        "/imports/pdf",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def pdf(request: Request, _scope: str = Depends(workspace)):
        """Convert one text PDF to ordered pages. No persistence or model requests."""
        if (
            request.headers.get("content-type", "").partition(";")[0].strip().lower()
            != "application/pdf"
        ):
            return JSONResponse({"error": "INVALID_SOURCE", "code": "pdf_type"}, status_code=415)
        try:
            return await run_in_threadpool(convert_pdf, await request.body())
        except PdfError as exc:
            return JSONResponse(
                {"error": "INVALID_SOURCE", "code": exc.code},
                status_code=503 if exc.code == "pdf_busy" else 422,
            )

    @router.post(
        "/imports/audio",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {MIME: {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def transcribe(
        request: Request, mode: Mode = "auto", more: bool = False, _scope: str = Depends(workspace)
    ):
        """Decode up to 96 seconds of raw 16 kHz mono signed little-endian PCM16 in memory.

        Send exactly 96 seconds with more=true when data follows. Advance only
        by the returned duration and include the unconsumed tail next time.
        """
        engine = request.app.state.speech
        if engine is None:
            return JSONResponse(
                {"error": "INVALID_SOURCE", "code": "speech_disabled"}, status_code=422
            )
        if (
            request.headers.get("content-type", "").strip().lower() != MIME
            or request.headers.get("content-encoding", "identity") != "identity"
        ):
            return JSONResponse({"error": "INVALID_SOURCE", "code": "speech_type"}, status_code=415)
        try:
            return await run_in_threadpool(engine.convert, await request.body(), mode, more)
        except SpeechError as exc:
            return JSONResponse(
                {"error": "INVALID_SOURCE", "code": exc.code},
                status_code=503 if exc.code == "speech_busy" else 422,
            )

    @router.post("/collections/inspect")
    def find_meetings(payload: Collection, _scope: str = Depends(workspace)):
        """Suggest line boundaries without storing the collection."""
        return inspect_collection(payload)

    @router.post("/collections/preview")
    def plan_meetings(payload: Selection, request: Request, scope: str = Depends(workspace)):
        return preview_collection(request.app.state.store, scope, payload)

    @router.post("/collections")
    def import_meetings(payload: SaveSelection, request: Request, scope: str = Depends(workspace)):
        return save_collection(request.app.state.store, scope, payload)

    @router.post("/imports/preview")
    def preview(payload: Intake, request: Request, scope: str = Depends(workspace)):
        return ingest(request.app.state.store, scope, payload)

    @router.post("/imports")
    def commit(payload: ImportRequest, request: Request, scope: str = Depends(workspace)):
        return ingest(request.app.state.store, scope, payload)

    @router.get("/sample")
    def sample(scope: str = Depends(workspace)):
        return sample_input()

    @router.get("/meetings/{mid}")
    def detail(mid: str, request: Request, scope: str = Depends(workspace)):
        doc = load(request.app.state.store, scope, mid)
        cache = request.app.state.studio.analysis
        return {
            **doc,
            "minutes": cache.get(scope, doc, "minutes", lambda: local_minutes(doc)),
            "chapters": cache.get(scope, doc, "chapters", lambda: outline(doc["turns"])),
            **request.app.state.studio.current(scope, doc),
            **followups(request.app.state.store, scope, doc, request.state.actor_id),
        }

    @router.post("/meetings/{mid}/terms/preview")
    def terms(mid: str, payload: TermReview, request: Request, scope: str = Depends(workspace)):
        doc = load(request.app.state.store, scope, mid)
        check_version(doc, payload)
        try:
            return preview_terms(doc, payload.query, payload.skip)
        except ValueError:
            raise HTTPException(422, detail="INVALID_CORRECTION") from None

    @router.post("/meetings/{mid}/corrections")
    def correction(
        mid: str, payload: Correction, request: Request, scope: str = Depends(workspace)
    ):
        try:
            result = correct(request.app.state.store, scope, mid, payload, request.state.actor_id)
            if payload.kind not in {"bookmark", "memo", "cue_review"}:
                request.app.state.studio.analysis.invalidate(scope, mid)
            return result
        except ValueError:
            raise HTTPException(422, detail="INVALID_CORRECTION") from None

    @router.post("/meetings/{mid}/ask")
    def ask(mid: str, payload: Ask, request: Request, scope: str = Depends(workspace)):
        doc = load(request.app.state.store, scope, mid)
        check_version(doc, payload)
        if payload.local_excerpts:
            if payload.semantic or payload.strict or payload.chapter_start:
                raise AgentError("invalid_tool_input")
            return local_excerpts(doc, payload.question, scope, request.app.state.studio.verifier)
        reranker = request.app.state.semantic if payload.semantic else None
        if payload.semantic and reranker is None:
            raise AgentError("semantic_unavailable")
        chapter = None
        total = len(doc["turns"])
        cache = request.app.state.studio.analysis
        if payload.chapter_start:
            rows = cache.get(scope, doc, "chapters", lambda: outline(doc["turns"]))
            doc, chapter = select_section(doc, payload.chapter_start, rows)
        summary = cache.get(
            scope, doc, "minutes", lambda: local_minutes(doc), section=payload.chapter_start
        )
        try:
            result = answer(
                doc, payload.question, summary, reranker=reranker, strict=payload.strict
            )
        except (RuntimeError, ValueError):
            if reranker is None:
                raise
            result = {
                **answer(doc, payload.question, summary, strict=payload.strict),
                "semantic_fallback": True,
            }
        if chapter:
            result.update(chapter=chapter, total_turns=total)
        return result

    @router.post("/meetings/{mid}/review-sentence")
    def inspect_sentence(
        mid: str, payload: SentenceRequest, request: Request, scope: str = Depends(workspace)
    ):
        """Review an ephemeral sentence against selected turns without calling any model."""
        store = request.app.state.store
        result = review_sentence(load(store, scope, mid), payload)
        check_version(load(store, scope, mid), payload)
        return result

    @router.post("/meetings/{mid}/rewrite")
    def shorter(
        mid: str, payload: RewriteRequest, request: Request, scope: str = Depends(workspace)
    ):
        """Create a transient one-turn draft using an explicitly configured local model."""
        state = request.app.state
        doc = load(state.store, scope, mid)
        result = rewrite(doc, payload, state.rewriter, state.studio.verifier)
        # Another client might have corrected or removed the source during decoding.
        check_version(load(state.store, scope, mid), payload)
        return result

    @router.post("/meetings/{mid}/tasks/preview")
    def preview_selection(
        mid: str, payload: Plan, request: Request, scope: str = Depends(workspace)
    ):
        return preview_tasks(request.app.state.store, scope, mid, payload, request.state.actor_id)

    @router.post("/meetings/{mid}/tasks")
    def publish(mid: str, payload: Confirmation, request: Request, scope: str = Depends(workspace)):
        return confirm_tasks(request.app.state.store, scope, mid, payload, request.state.actor_id)

    @router.get("/tasks/{task_id}")
    def task(task_id: str, request: Request, scope: str = Depends(workspace)):
        return task_detail(request.app.state.store, scope, task_id)

    @router.post("/meetings/{mid}/followups")
    def follow(mid: str, payload: Followup, request: Request, scope: str = Depends(workspace)):
        return apply_followup(request.app.state.store, scope, mid, payload, request.state.actor_id)

    @router.post("/meetings/{mid}/verify")
    def verify(mid: str, payload: Manuscript, request: Request, scope: str = Depends(workspace)):
        doc = load(request.app.state.store, scope, mid)
        check_version(doc, payload)
        try:
            return check_draft(payload.draft, doc, request.app.state.studio.verifier)
        except ValueError:
            raise AgentError("invalid_draft") from None

    @router.post("/meetings/{mid}/assist/preview")
    def disclosure(
        mid: str, payload: ToolRequest, request: Request, scope: str = Depends(workspace)
    ):
        doc = load(request.app.state.store, scope, mid)
        jobs = request.app.state.studio
        return prepare(doc, payload, jobs.gateway, scope, jobs.verifier).preview

    @router.post("/meetings/{mid}/assist", status_code=202)
    def start(mid: str, payload: ApprovedTool, request: Request, scope: str = Depends(workspace)):
        doc = load(request.app.state.store, scope, mid)
        return request.app.state.studio.start(scope, doc, payload)

    @router.get("/jobs/{job_id}")
    def job(job_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.studio.get(scope, job_id)

    @router.get("/projects/{pid}/decisions")
    def decisions(pid: str, request: Request, scope: str = Depends(workspace)):
        store = request.app.state.store
        with store._connection() as db:
            store._product_project(db, scope, pid)
            return {
                "decisions": [
                    dict(r)
                    for r in db.execute(
                        """SELECT decision_id,meeting_id,title,detail,status,supersedes_id
                   FROM project_decisions WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC""",
                        (scope, pid),
                    )
                ]
            }

    @router.post("/search")
    def find(payload: Search, request: Request, scope: str = Depends(workspace)):
        return search(request.app.state.store, scope, payload)

    @router.post("/task-review")
    def task_review(payload: ReviewQuery, request: Request, scope: str = Depends(workspace)):
        return review(
            request.app.state.store,
            scope,
            payload,
            request.state.actor_id,
            request.app.state.studio.analysis,
        )

    @router.post("/investigate")
    def project_inquiry(payload: Inquiry, request: Request, scope: str = Depends(workspace)):
        return investigate(request.app.state.store, scope, payload, request.app.state.planner)

    @router.post("/brief")
    def briefing(payload: Agenda, request: Request, scope: str = Depends(workspace)):
        return brief(request.app.state.store, scope, payload)

    @router.patch("/meetings/{mid}/flags")
    def set_flags(mid: str, payload: Flags, request: Request, scope: str = Depends(workspace)):
        return flags(request.app.state.store, scope, mid, payload)

    @router.post("/meetings/{mid}/export")
    def export(mid: str, payload: Export, request: Request, scope: str = Depends(workspace)):
        state = request.app.state
        doc = load(state.store, scope, mid)
        tasks = [] if mid == "sample" else state.store.list_product_tasks(scope, meeting_id=mid)
        ai = state.studio.current(scope, doc)["ai_minutes"] if payload.ai else None
        if payload.ai and payload.job_id:
            job = state.studio.get(scope, payload.job_id)
            if (
                job["meeting_id"] != mid
                or job["tool"] != "minutes"
                or job["status"] != "completed"
                or job["source_revision"] != doc["source_revision"]
                or job["content_revision"] != doc["content_revision"]
            ):
                raise Conflict("invalid export selection", "stale_document")
            ai = job["result"]
        return export_document(doc, ai, tasks, payload)

    app.include_router(router)
