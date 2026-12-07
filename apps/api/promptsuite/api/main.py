import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from promptsuite import __version__
from promptsuite.api.config import get_settings
from promptsuite.api.db import get_engine, get_sessionmaker
from promptsuite.api.errors import AppError
from promptsuite.api.logging import configure_logging
from promptsuite.api.ratelimit import rate_limit
from promptsuite.api.routers import auth, models, prompts, runs, stats, suites, users

logger = logging.getLogger("promptsuite.api")


def _error(status: int, code: str, message: str, details: Any = None, headers: dict[str, str] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body, headers=headers)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    worker = None
    if settings.embedded_worker and settings.environment != "test":
        from promptsuite.api.worker import EmbeddedWorker, RunWorker

        worker = EmbeddedWorker(RunWorker(get_sessionmaker(), settings))
        worker.start()
    app.state.worker = worker
    yield
    if worker is not None:
        worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.environment != "test":
        configure_logging()
    app = FastAPI(
        title="PromptSuite API",
        version=__version__,
        description="Versioned prompts, test suites, multi-model evaluation runs, regression detection and CI gates.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["authorization", "content-type"],
    )

    @app.middleware("http")
    async def access_log(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        if request.url.path != "/health":
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "request_id": request_id,
                },
            )
        return response

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        headers = {"retry-after": str(exc.details["retryAfter"])} if exc.status_code == 429 and isinstance(exc.details, dict) else None
        return _error(exc.status_code, exc.code, exc.message, exc.details, headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "path": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path")),
                "message": str(e["msg"]).removeprefix("Value error, "),
            }
            for e in exc.errors()
        ]
        return _error(400, "VALIDATION_ERROR", "Request validation failed", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error", exc_info=exc)
        return _error(500, "INTERNAL_ERROR", "Internal server error")

    @app.get("/health", tags=["health"])
    def health() -> dict[str, Any]:
        with get_engine().connect() as c:
            c.execute(text("select 1"))
        worker = getattr(app.state, "worker", None)
        return {"status": "ok", "version": __version__, "worker": "embedded" if worker is not None else "external"}

    limited = [Depends(rate_limit("api", lambda: get_settings().rate_limit_per_minute))]
    for r in (auth.router, users.router, models.router, prompts.router, suites.router, runs.router, stats.router):
        app.include_router(r, prefix="/api", dependencies=limited)
    return app


app = create_app()
