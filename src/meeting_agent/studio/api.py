"""Local studio REST entry points. The existing server resolves workspace and actor."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from meeting_agent import __version__
from meeting_agent.studio.library import catalog, ingest
from meeting_agent.studio.sources import ImportRequest, Intake, SourceError


def install_studio(app, workspace):
    router = APIRouter(prefix="/v1/studio", tags=["Meeting Studio"])

    @app.exception_handler(SourceError)
    async def source_error(_request, exc):
        return JSONResponse(
            {"error": "INVALID_SOURCE", "code": exc.code, "part": exc.part, "cue": exc.cue},
            status_code=422,
        )

    @router.get("/library")
    def library(request: Request, scope: str = Depends(workspace)):
        return {**catalog(request.app.state.store, scope), "version": __version__}

    @router.post("/imports/preview")
    def preview(payload: Intake, request: Request, scope: str = Depends(workspace)):
        return ingest(request.app.state.store, scope, payload)

    @router.post("/imports")
    def commit(payload: ImportRequest, request: Request, scope: str = Depends(workspace)):
        return ingest(request.app.state.store, scope, payload)

    app.include_router(router)
