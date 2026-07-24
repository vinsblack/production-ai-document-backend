import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.dependencies import get_metrics, get_queue_client, get_rate_limiter
from app.api.router import api_router
from app.api.routes import health, metrics
from app.core.config import get_settings
from app.core.context import bound_context, resolve_correlation_id
from app.core.exceptions import DomainError
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.db.session import engine

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger("app.requests")
METRIC_HTTP_METHODS = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    if get_queue_client.cache_info().currsize:
        await get_queue_client().close()
        get_queue_client.cache_clear()
    if get_rate_limiter.cache_info().currsize:
        await get_rate_limiter().close()
        get_rate_limiter.cache_clear()
    if telemetry_runtime is not None:
        telemetry_runtime.shutdown()
    await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    debug=settings.debug,
    lifespan=lifespan,
)
app.include_router(api_router, prefix=settings.api_prefix)
app.include_router(health.router)
app.include_router(metrics.router)


@app.middleware("http")
async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
    correlation_id = resolve_correlation_id(
        request.headers.get("X-Correlation-ID"),
        request.headers.get("X-Request-ID"),
    )
    request.state.correlation_id = correlation_id
    request.state.request_id = correlation_id
    request_metrics_provider = request.app.dependency_overrides.get(get_metrics)
    request_metrics = (
        request_metrics_provider() if request_metrics_provider else get_metrics()
    )
    with bound_context(
        correlation_id=correlation_id,
        actor_id=None,
        authentication_method=None,
    ):
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Correlation-ID"] = correlation_id
            response.headers["X-Request-ID"] = correlation_id
            return response
        finally:
            duration_seconds = time.perf_counter() - start
            request_metrics.request_duration.labels(
                method=(
                    request.method if request.method in METRIC_HTTP_METHODS else "OTHER"
                ),
                status_code=str(status_code),
            ).observe(duration_seconds)
            logger.info(
                "request_completed",
                extra={
                    "request_id": correlation_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round(duration_seconds * 1000, 2),
                    "document_id": getattr(request.state, "document_id", None),
                    "job_id": getattr(request.state, "job_id", None),
                    "provider": getattr(request.state, "provider", settings.ai_provider),
                },
            )


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    error = {
        "code": exc.code,
        "message": exc.message,
        "request_id": request.state.request_id,
    }
    if exc.details is not None:
        error["details"] = exc.details
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={"error": error},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    del exc
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "REQUEST_VALIDATION_ERROR",
                "message": "The request is invalid.",
                "request_id": request.state.request_id,
            }
        },
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "unhandled_error",
        extra={
            "request_id": request.state.request_id,
            "path": request.url.path,
            "error_type": type(exc).__name__,
        },
    )
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "An unexpected error occurred.",
                "request_id": request.state.request_id,
            }
        },
    )


telemetry_runtime = configure_telemetry(settings, engine, app=app)

