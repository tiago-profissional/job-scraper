"""API do painel de controle (FastAPI). Rodar só em 127.0.0.1, com ADMIN_TOKEN."""
from pathlib import Path
from typing import Literal

import pymysql
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from starlette.middleware.trustedhost import TrustedHostMiddleware

from scraper.panel import store
from scraper.panel.security import (
    ALLOWED_HOSTS,
    load_admin_token,
    make_token_check,
)

STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {
    "/admin": ("admin.html", "text/html; charset=utf-8"),
    "/admin/app.js": ("admin.js", "text/javascript; charset=utf-8"),
    "/admin/app.css": ("admin.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


class SourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def _accepted(run_id: int) -> JSONResponse:
    return JSONResponse(status_code=202, content={"run_id": run_id, "status": "queued"})


def create_app(token: str | None = None) -> FastAPI:
    token = token or load_admin_token()  # sem token válido o painel nem sobe
    # Sem /docs e /openapi.json: menos superfície exposta
    app = FastAPI(title="Painel do scraper", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(store.NotFound)
    async def not_found(_, err: store.NotFound):
        return JSONResponse(status_code=404, content={"detail": str(err)})

    @app.exception_handler(store.Conflict)
    async def conflict(_, err: store.Conflict):
        return JSONResponse(status_code=409, content={"detail": str(err)})

    @app.exception_handler(pymysql.MySQLError)
    async def database_error(_, err: pymysql.MySQLError):
        missing = (
            isinstance(err, pymysql.err.ProgrammingError)
            and err.args
            and err.args[0] == 1146
            and "scraper_" in str(err)
        )
        detail = (
            "Tabelas da Fase 3 ausentes: aplique migrations/002_fase3_painel.sql."
            if missing
            else "Banco de dados indisponível."
        )
        return JSONResponse(status_code=503, content={"detail": detail})

    # ---------- sem token: não mostram dados ----------

    @app.get("/health")
    def health():
        return {"status": "ok", "database": "ok" if store.database_is_up() else "unavailable"}

    def static_page(path: str):
        filename, media_type = STATIC_FILES[path]

        def serve():
            return Response((STATIC_DIR / filename).read_bytes(), media_type=media_type)

        return serve

    for path in STATIC_FILES:
        app.add_api_route(path, static_page(path), methods=["GET"], include_in_schema=False)

    # ---------- com token ----------

    api = APIRouter(dependencies=[Depends(make_token_check(token))])

    @api.get("/sources")
    def get_sources():
        return store.list_sources()

    @api.patch("/sources/{source_id}")
    def patch_source(source_id: str, body: SourceUpdate):
        return store.set_source_enabled(source_id, body.enabled)

    @api.post("/sources/{source_id}/run", status_code=202)
    def run_source(source_id: str):
        return _accepted(store.enqueue_source_run(source_id))

    @api.get("/runs")
    def get_runs(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        status: Literal["queued", "running", "succeeded", "failed"] | None = None,
        source: str | None = Query(None, max_length=50),
    ):
        return store.list_runs(limit=limit, offset=offset, status=status, source=source)

    @api.get("/runs/{run_id}")
    def get_run(run_id: int):
        return store.get_run(run_id)

    @api.post("/runs/{run_id}/retry", status_code=202)
    def retry_run(run_id: int):
        return _accepted(store.retry_run(run_id))

    @api.get("/jobs/staging")
    def get_staging(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        return store.list_staging(limit=limit, offset=offset)

    @api.post("/jobs/{item_id}/approve", status_code=202)
    def approve(item_id: int):
        return _accepted(store.enqueue_approve_run(item_id))

    @api.post("/jobs/{item_id}/reject")
    def reject(item_id: int):
        store.reject_item(item_id)
        return {"id": item_id, "status": "rejected"}

    @api.get("/metrics/summary")
    def metrics():
        return store.metrics_summary()

    app.include_router(api)
    return app
