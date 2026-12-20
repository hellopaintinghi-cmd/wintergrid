"""WinterGrid API. Local: `python scripts/start_backend.py`. AWS Lambda: `backend.app.main.handler`."""
from __future__ import annotations

import logging
import time

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .api import copilot, intelligence, operations, planning
from .config import Settings
from .dependencies import A, get_app
from .errors import DomainError, Starting, Unauthorized
from .middleware.http import Guard, error_body
from .schemas.models import DevTokenIn, ErrorOut

log = logging.getLogger("wintergrid")
PREFIX = "/api/v1"
WARM = {"wintergrid": "warm"}
NAMES = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


def create_api(cfg: Settings | None = None) -> FastAPI:
    cfg = cfg or Settings()
    api = FastAPI(title="WinterGrid API", version="1.0.0", openapi_url=f"{PREFIX}/openapi.json", docs_url=f"{PREFIX}/docs", redoc_url=None,
                  description="Humanitarian winter-relief coordination. Operational data is synthetic; plans are proposals that people approve.",
                  responses={c: {"model": ErrorOut, "description": d} for c, d in ((401, "Missing or invalid token"), (403, "Not allowed for this role or organisation"), (404, "Unknown id"), (422, "Invalid input"))})
    api.add_middleware(GZipMiddleware, minimum_size=2000)
    if cfg.cors_origins:
        api.add_middleware(CORSMiddleware, allow_origins=list(cfg.cors_origins), allow_methods=["GET", "POST", "PATCH"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Correlation-Id"],
                           expose_headers=["X-Correlation-Id"], max_age=600)
    api.add_middleware(Guard, max_body=cfg.max_body_bytes, per_minute=cfg.rate_per_minute)

    def reply(req: Request, status: int, code: str, msg: str, details: dict | None = None) -> JSONResponse:
        return JSONResponse(error_body(code, msg, req.state.correlation_id, details), status)

    @api.exception_handler(DomainError)
    def domain(req: Request, e: DomainError):
        r = reply(req, e.status, e.code, e.message, e.details)
        if isinstance(e, Unauthorized):
            r.headers["WWW-Authenticate"] = "Bearer"
        if e.status == 503:
            r.headers["Retry-After"] = "1"
        return r

    @api.exception_handler(RequestValidationError)
    def invalid(req: Request, e: RequestValidationError):
        return reply(req, 422, "VALIDATION_ERROR", "the request is not valid", {"fields": [{"field": ".".join(str(x) for x in i["loc"]), "problem": i["msg"]} for i in e.errors()[:20]]})

    @api.exception_handler(HTTPException)
    def http(req: Request, e: HTTPException):
        return reply(req, e.status_code, NAMES.get(e.status_code, "HTTP_ERROR"), str(e.detail))

    @api.exception_handler(BotoCoreError)
    @api.exception_handler(ClientError)
    def aws(req: Request, e: Exception):
        log.error("AWS call failed correlation_id=%s %s: %s", req.state.correlation_id, type(e).__name__, e)
        return reply(req, 503, "DEPENDENCY_UNAVAILABLE", "a storage or messaging service is unavailable; retry shortly")

    v1 = APIRouter(prefix=PREFIX)

    @v1.get("/health", tags=["system"])
    def health() -> dict:
        """The process is alive."""
        return {"status": "ok"}

    @v1.get("/ready", tags=["system"], responses={503: {"description": "The datastore is not reachable"}})
    def ready(app: A):
        """The datastore answers. Engines load on first use."""
        try:
            ok = app.store.exists()
        except (BotoCoreError, ClientError):
            ok = False
        return JSONResponse({"status": "ready" if ok else "not_ready", "datastore": ok, "engines_loaded": app.intelligence.loaded(), "environment": cfg.env}, 200 if ok else 503)

    if cfg.auth_mode == "dev":                           # Settings refuses dev mode in production and on AWS
        from .auth.tokens import dev_token

        @v1.post("/dev/token", tags=["development only"])
        def token(body: DevTokenIn, app: A) -> dict:
            """Local sign-in for seeded demo users. This route does not exist in production."""
            u = app.store.get(f"USER#{body.user}", "PROFILE")
            if not u:
                raise Unauthorized("unknown demo user")
            return {"access_token": dev_token(cfg, u["sub"], u["role"]), "token_type": "Bearer", "role": u["role"]}
    for m in (intelligence, operations, planning, copilot):
        v1.include_router(m.r)
    api.include_router(v1)
    return api


def lambda_handler(app):
    """API requests, plus the timer of template.yaml that keeps a few Lambdas loaded. API Gateway never sends WARM events."""
    from mangum import Mangum
    web, engines = Mangum(create_api(app.cfg), lifespan="off"), app.intelligence
    engines.load_wait = 20                                   # API Gateway gives up after 30 s

    def handler(event, context):
        if event != WARM:
            return web(event, context)
        t = time.monotonic()
        try:
            engines.opt
        except Starting:
            log.info("engines still loading")
        time.sleep(max(0.0, 0.5 - (time.monotonic() - t)))   # stay busy, so that simultaneous timers reach different Lambdas
        return {"engines_loaded": engines.loaded()}
    return handler


def __getattr__(name: str):
    """`app` and `handler` are created on first access, so importing this module needs no environment."""
    if name == "app":
        globals()["app"] = create_api(get_app().cfg)
        return globals()["app"]
    if name == "handler":
        globals()["handler"] = lambda_handler(get_app())
        return globals()["handler"]
    raise AttributeError(name)
