"""Local-first HTTP surface; workspace authority comes from server-side API keys."""

import hashlib
import hmac
import json
import re
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse

from meeting_agent import __version__
from meeting_agent.config import Settings
from meeting_agent.embeddings import EmbeddingError
from meeting_agent.feishu_delivery import FeishuConfig, FeishuDeliveryService
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.product_api import SHARES_SCHEMA, install_product_routes
from meeting_agent.product_jobs import ProductJobs
from meeting_agent.provider import ModelPort, make_model
from meeting_agent.review_packets import ReviewResolutionRequest
from meeting_agent.schemas import (
    ApprovalRequest,
    MeetingInput,
    ProposalCancelRequest,
    ProposalEditRequest,
    RunRequest,
)
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store
from meeting_agent.studio.api import SCHEMA as STUDIO_SCHEMA
from meeting_agent.studio.api import install_studio
from meeting_agent.studio.gateway import Gateway, GatewaySettings
from meeting_agent.studio.jobs import StudioJobs
from meeting_agent.studio.pdf_import import LIMIT as PDF_LIMIT
from meeting_agent.studio.pdf_import import PATH as PDF_PATH
from meeting_agent.studio.speech_import import LIMIT as AUDIO_LIMIT
from meeting_agent.studio.speech_import import PATH as AUDIO_PATH
from meeting_agent.studio.word_import import LIMIT as WORD_LIMIT
from meeting_agent.studio.word_import import PATH as WORD_PATH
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
        limit = self.max_bytes
        if scope["method"] == "POST":
            limit = {PDF_PATH: PDF_LIMIT, AUDIO_PATH: AUDIO_LIMIT, WORD_PATH: WORD_LIMIT}.get(scope.get("path"), limit)
        size, messages = 0, []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > limit:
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


def _web_bundle(root: Path):
    """Keep all local pages and modules paired with the running API.

    An editable checkout can change while a server keeps running. Serving
    modules directly from disk would mix tomorrow's client with today's API.
    """
    types = {
        ".html": "text/html",
        ".js": "text/javascript",
        ".css": "text/css",
        ".svg": "image/svg+xml",
    }
    bundle = {}
    for folder in (root, root / "studio"):
        if folder.is_symlink():
            raise ValueError("web assets must be packaged files")
        for file in folder.iterdir():
            if file.suffix not in types or file.is_symlink() or not file.is_file():
                continue
            content = file.read_bytes()
            stamp = hashlib.sha256(content).hexdigest()
            bundle[file.relative_to(root).as_posix()] = content, types[file.suffix], f'"{stamp}"'
    return bundle


def create_app(settings: Settings | None = None, model: ModelPort | None = None, *,
               gateway: Gateway | None = None, offline: bool = False, semantic=None, speech=None, verifier=None, planner=None,
               rewriter=None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with ExitStack() as resources:
            app.state.store = Store(settings.data_dir / "business.db")
            resources.callback(app.state.store.close)
            app.state.retriever = RetrievalService(settings)
            resources.callback(app.state.retriever.close)
            app.state.workflow = Workflow(
                app.state.store,
                model or make_model(settings),
                settings.data_dir / "checkpoints.db",
                max_context_chars=settings.max_context_chars,
                retriever=app.state.retriever,
                **settings.workflow_options,
            )
            resources.callback(app.state.workflow.close)
            with app.state.store._connection() as connection:
                connection.executescript(SHARES_SCHEMA)
                connection.executescript(STUDIO_SCHEMA)
            app.state.feishu = (
                FeishuDeliveryService(app.state.store, FeishuConfig.from_env({}))
                if offline
                else FeishuDeliveryService(app.state.store)
            )
            resources.callback(app.state.feishu.close)
            app.state.product_jobs = ProductJobs(app.state.store, app.state.workflow)
            resources.callback(app.state.product_jobs.close)
            configured = (
                Gateway(GatewaySettings(_env_file=None, BOHRIUM_API_KEY=""))
                if offline
                else gateway or Gateway(GatewaySettings())
            )
            app.state.planner = planner
            app.state.rewriter = rewriter
            app.state.semantic = semantic
            app.state.speech = speech
            app.state.studio = StudioJobs(app.state.store, configured, verifier)
            resources.callback(app.state.studio.close)
            yield

    app = FastAPI(
        title="会迹 · Meeting Agent",
        version=__version__,
        lifespan=lifespan,
        description="工作台使用 /v1/studio。会议转写、校正、带依据的归纳、发布核对、人工确认与后续进度。保留原 /v1 和 /v1/product 接口。",
    )
    app.add_middleware(BodyLimitMiddleware)

    assets = _web_bundle(Path(__file__).parent / "web")

    @app.api_route("/web/{path:path}", methods=["GET", "HEAD"],
                   include_in_schema=False, name="workbench-assets")
    def workbench_asset(path: str, request: Request):
        if path not in assets:
            raise HTTPException(404)
        data, mime, etag = assets[path]
        headers = {"Cache-Control": "no-cache", "ETag": etag}
        validators = request.headers.get("if-none-match", "").split(",")
        if any(tag.strip().removeprefix("W/") in {etag, "*"} for tag in validators):
            return Response(status_code=304, headers=headers)
        headers["Content-Length"] = str(len(data))
        return Response(data if request.method == "GET" else b"", media_type=mime, headers=headers)

    @app.get("/", include_in_schema=False)
    @app.get("/meetings/{meeting_id}", include_in_schema=False)
    def browser_entry():
        data, mime, _ = assets["studio/index.html"]
        return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.get("/classic", include_in_schema=False)
    @app.get("/share/{token}", include_in_schema=False)
    def prior_workbench():
        data, mime, _ = assets["index.html"]
        return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def workbench_headers(request: Request, call_next):
        if not settings.api_tokens:
            # Require a loopback Host in addition to the peer check in workspace().
            host = request.headers.get("host", "")
            local = re.fullmatch(
                r"(?:127\.0\.0\.1|localhost\.?|\[::1\])(?::[0-9]{1,5})?", host, re.I
            )
            testing = (
                request.client and request.client.host == "testclient" and host == "testserver"
            )
            if not local and not testing:
                return JSONResponse({"error": "LOCAL_MODE_ONLY"}, status_code=403)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith(
            "/v1/"
        ):
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"error": "ORIGIN_MISMATCH"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Meeting-Studio-Version"] = __version__
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith(("/web/studio/", "/meetings/")) or request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "media-src 'self' blob:; img-src 'self' data: blob:; object-src 'none'; "
                "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
            response.headers["Cache-Control"] = "no-cache"
        if request.url.path.startswith("/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/favicon.ico", include_in_schema=False, status_code=204)
    def favicon():
        return Response(status_code=204)

    def workspace(request: Request, x_api_key: str | None = Header(default=None)) -> str:
        if not settings.api_tokens:
            # Host binding is also checked by the CLI. Direct uvicorn usage cannot bypass
            # this peer check in unauthenticated mode. Reverse proxy use requires keys.
            host = request.client.host if request.client else ""
            if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
                raise HTTPException(403, detail="LOCAL_MODE_ONLY")
            request.state.actor_id = "local-api"
            return "local"
        if x_api_key:
            for name, token in settings.api_tokens.items():
                if hmac.compare_digest(x_api_key.encode("utf-8"), token.get_secret_value().encode("utf-8")):
                    request.state.actor_id = f"api-key:{name}"
                    return name
        raise HTTPException(401, detail="INVALID_API_KEY")

    @app.exception_handler(NotFound)
    async def missing(_request, _exc):
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request, exc):
        code = getattr(exc, "code", "conflict")
        # Exceptions are allowed to carry diagnostics internally; never echo them.
        code = code if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", code) else "conflict"
        return JSONResponse({"error": "CONFLICT", "code": code}, status_code=409)

    @app.exception_handler(Forbidden)
    async def forbidden(_request, exc):
        code = getattr(exc, "code", "forbidden")
        code = code if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", code) else "forbidden"
        return JSONResponse({"error": "FORBIDDEN", "code": code}, status_code=403)

    @app.exception_handler(EmbeddingError)
    @app.exception_handler(VectorIndexError)
    async def retrieval_unavailable(_request, exc):
        return JSONResponse({"error": "RETRIEVAL_BACKEND_UNAVAILABLE", "reason": type(exc).__name__}, status_code=503)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc):
        # FastAPI's default errors include input values; transcripts do not belong there.
        issues = []
        for error in exc.errors():
            location = list(error["loc"])
            if error["type"] == "extra_forbidden" and location:
                # An unknown JSON property name is also untrusted input.
                location[-1] = "<unknown_field>"
            issues.append({"loc": location, "type": error["type"]})
        return JSONResponse({"error": "INVALID_REQUEST", "issues": issues}, status_code=422)

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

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

    @app.get("/v1/meetings/{meeting_id}/hierarchy")
    def hierarchy(meeting_id: str, request: Request, scope: str = Depends(workspace)):
        source = request.app.state.store.get_chunks(scope, meeting_id)
        result = request.app.state.retriever.prepare_hierarchy(scope, meeting_id, source)
        return {"children": [chunk.model_dump() for chunk in result.children],
                "parents": [chunk.model_dump() for chunk in result.parents],
                "diagnostics": result.diagnostics}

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
        return request.app.state.workflow.resume(scope, run_id, payload,
                                                 actor_id=request.state.actor_id)

    @app.get("/v1/runs/{run_id}/proposal")
    def proposal(run_id: str, request: Request, scope: str = Depends(workspace)):
        current = request.app.state.store.get_proposal(scope, run_id)
        if current is None:
            raise NotFound()
        return current

    @app.get("/v1/runs/{run_id}/proposal/history")
    def proposal_history(run_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.store.list_proposal_versions(scope, run_id)

    @app.get("/v1/runs/{run_id}/review-packet")
    def review_packet(run_id: str, request: Request, scope: str = Depends(workspace)):
        request.app.state.workflow.get(scope, run_id)
        return request.app.state.store.get_review_packet(scope, run_id)

    @app.post("/v1/runs/{run_id}/review-packet/resolutions", status_code=201)
    def resolve_review_packet(run_id: str, payload: ReviewResolutionRequest, request: Request,
                              scope: str = Depends(workspace)):
        return request.app.state.workflow.resolve_review_packet(scope, run_id, payload,
                                                                 actor_id=request.state.actor_id)

    @app.post("/v1/runs/{run_id}/proposal/revisions", status_code=201)
    def edit_proposal(run_id: str, payload: ProposalEditRequest, request: Request,
                      scope: str = Depends(workspace)):
        return request.app.state.workflow.edit_proposal(scope, run_id, payload,
                                                        actor_id=request.state.actor_id)

    @app.post("/v1/runs/{run_id}/cancel")
    def cancel(run_id: str, payload: ProposalCancelRequest, request: Request,
               scope: str = Depends(workspace)):
        return request.app.state.workflow.cancel(scope, run_id, payload,
                                                 actor_id=request.state.actor_id)

    @app.post("/v1/runs/{run_id}/retry")
    def retry(run_id: str, request: Request, scope: str = Depends(workspace)):
        return request.app.state.workflow.retry(scope, run_id, actor_id=request.state.actor_id)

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

    install_product_routes(app, settings, workspace)
    install_studio(app, workspace)
    return app
