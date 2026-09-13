"""Local-first HTTP surface; workspace authority comes from server-side API keys."""

import hmac
import json
from contextlib import ExitStack, asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

from meeting_agent.config import Settings
from meeting_agent.embeddings import EmbeddingError
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.provider import ModelPort, make_model
from meeting_agent.schemas import ApprovalRequest, MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store
from meeting_agent.vector_index import VectorIndexError
from meeting_agent.workflow import Workflow


class BodyLimitMiddleware:
    """Count actual ASGI bytes, including chunked bodies, before JSON decoding."""

    def __init__(self, app, max_bytes: int = 1_000_000):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        size, messages = 0, []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                response = JSONResponse({"error": "REQUEST_TOO_LARGE"}, status_code=413)
                await response(scope, receive, send)
                return
            messages.append(message)
            if not message.get("more_body", False):
                break
        cursor = iter(messages)

        async def replay():
            return next(cursor, {"type": "http.request", "body": b"", "more_body": False})

        await self.app(scope, replay, send)


def create_app(settings: Settings | None = None, model: ModelPort | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with ExitStack() as resources:
            app.state.store = Store(settings.data_dir / "business.db")
            resources.callback(app.state.store.close)
            app.state.retriever = RetrievalService(settings)
            resources.callback(app.state.retriever.close)
            app.state.workflow = Workflow(app.state.store, model or make_model(settings),
                                          settings.data_dir / "checkpoints.db",
                                          max_context_chars=settings.max_context_chars,
                                          retriever=app.state.retriever)
            resources.callback(app.state.workflow.close)
            yield

    app = FastAPI(title="DecisionOps Agent", version="0.1.0", lifespan=lifespan,
                  description="会议证据检索 → 可追溯回答 → 人工审批 → 幂等本地任务。/events 是持久事件回放。")
    app.add_middleware(BodyLimitMiddleware)

    def workspace(request: Request, x_api_key: str | None = Header(default=None)) -> str:
        if not settings.api_tokens:
            # Host binding is also checked by the CLI. Direct uvicorn usage cannot bypass
            # this peer check in unauthenticated mode. Reverse proxy use requires keys.
            host = request.client.host if request.client else ""
            if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
                raise HTTPException(403, detail="LOCAL_MODE_ONLY")
            return "local"
        if x_api_key:
            for name, token in settings.api_tokens.items():
                if hmac.compare_digest(x_api_key.encode("utf-8"), token.get_secret_value().encode("utf-8")):
                    return name
        raise HTTPException(401, detail="INVALID_API_KEY")

    @app.exception_handler(NotFound)
    async def missing(_request, _exc):
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request, _exc):
        return JSONResponse({"error": "CONFLICT"}, status_code=409)

    @app.exception_handler(Forbidden)
    async def forbidden(_request, _exc):
        return JSONResponse({"error": "FORBIDDEN"}, status_code=403)

    @app.exception_handler(EmbeddingError)
    @app.exception_handler(VectorIndexError)
    async def retrieval_unavailable(_request, exc):
        return JSONResponse({"error": "RETRIEVAL_BACKEND_UNAVAILABLE", "reason": type(exc).__name__}, status_code=503)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc):
        # FastAPI's default errors include input values; transcripts do not belong there.
        issues = [{"loc": error["loc"], "type": error["type"]} for error in exc.errors()]
        return JSONResponse({"error": "INVALID_REQUEST", "issues": issues}, status_code=422)

    @app.get("/health")
    def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.post("/v1/meetings", status_code=201)
    def ingest(payload: MeetingInput, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.create_meeting(scope, payload)

    @app.get("/v1/meetings")
    def meetings(request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.list_meetings(scope)

    @app.get("/v1/meetings/{meeting_id}")
    def meeting(meeting_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.get_meeting(scope, meeting_id)

    @app.get("/v1/meetings/{meeting_id}/chunks")
    def chunks(meeting_id: str, request: Request, scope: str = Depends(workspace)):
        return [c.model_dump() for c in request.app.state.store.get_chunks(scope, meeting_id)]

    @app.post("/v1/meetings/{meeting_id}/index")
    def index_meeting(meeting_id: str, request: Request, force: bool = False,
                      scope: str = Depends(workspace)):
        chunks = request.app.state.store.get_chunks(scope, meeting_id)
        return request.app.state.retriever.index_meeting(scope, meeting_id, chunks, force=force)

    @app.post("/v1/runs")
    def run(payload: RunRequest, request: Request, scope: str = Depends(workspace)):
        return request.app.state.workflow.start(scope, payload)

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.workflow.get(scope, run_id)

    @app.post("/v1/runs/{run_id}/approval")
    def approve(run_id: str, payload: ApprovalRequest, request: Request,
                scope: str = Depends(workspace)):
        return request.app.state.workflow.resume(scope, run_id, payload)

    @app.post("/v1/runs/{run_id}/retry")
    def retry(run_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.workflow.retry(scope, run_id)

    @app.get("/v1/runs/{run_id}/events")
    def events(run_id: str, request: Request, after: int = Query(default=0, ge=0, le=2**63-1),
               last_event_id: str | None = Header(default=None), scope: str = Depends(workspace)):
        if last_event_id is not None:
            try:
                cursor = int(last_event_id)
                if not 0 <= cursor <= 2**63-1:
                    raise ValueError("cursor out of range")
                after = max(after, cursor)
            except ValueError:
                raise HTTPException(422, detail="INVALID_EVENT_CURSOR") from None
        rows = request.app.state.store.list_events(scope, run_id, after=after)

        def replay():
            for row in rows:
                event_id = row.get("id", row.get("event_id"))
                yield f"id: {event_id}\nevent: {row['event']}\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"

        return StreamingResponse(replay(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/v1/tasks")
    def tasks(request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.list_tasks(scope)

    return app
