from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI
from opentelemetry import context, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings

_TRACER_NAME = "production-ai-document-backend"
_TRACE_PROPAGATOR = TraceContextTextMapPropagator()


def sanitize_url(value: str) -> str:
    """Retain only the network origin before a URL becomes trace metadata."""
    parsed = urlsplit(value)
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _sanitize_span_url(span: Any, value: str) -> None:
    if not span.is_recording():
        return
    sanitized = sanitize_url(value)
    # Set both the stable and legacy semantic-convention keys during migration.
    span.set_attribute("url.full", sanitized)
    span.set_attribute("http.url", sanitized)
    span.set_attribute("url.path", "/")
    span.set_attribute("http.target", "/")


def _server_request_hook(span: Any, scope: dict[str, Any]) -> None:
    scheme = scope.get("scheme", "http")
    server = scope.get("server")
    host = server[0] if server else ""
    port = server[1] if server else None
    authority = f"{host}:{port}" if host and port else host
    path = scope.get("path", "")
    _sanitize_span_url(span, f"{scheme}://{authority}{path}")
    route = getattr(scope.get("route"), "path", None)
    if route and span.is_recording():
        span.set_attribute("url.path", route)
        span.set_attribute("http.target", route)


def _httpx_request_hook(span: Any, request: Any) -> None:
    method, url, _headers, _stream, _extensions = request
    del method
    _sanitize_span_url(span, str(url))


@dataclass(slots=True)
class TelemetryRuntime:
    provider: TracerProvider
    app: FastAPI | None = None

    def shutdown(self) -> None:
        self.provider.force_flush()
        self.provider.shutdown()


def _build_provider(
    settings: Settings,
    span_exporter: SpanExporter | None = None,
) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": settings.otel_service_name,
                "deployment.environment.name": settings.environment,
            }
        )
    )
    if span_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    elif settings.otel_exporter_otlp_endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
            )
        )
    return provider


def configure_telemetry(
    settings: Settings,
    engine: AsyncEngine,
    *,
    app: FastAPI | None = None,
    span_exporter: SpanExporter | None = None,
) -> TelemetryRuntime | None:
    if not settings.otel_tracing_enabled:
        return None

    provider = _build_provider(settings, span_exporter)
    trace.set_tracer_provider(provider)
    if app is not None:
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=provider,
            server_request_hook=_server_request_hook,
        )
    SQLAlchemyInstrumentor().instrument(
        engine=engine.sync_engine,
        tracer_provider=provider,
    )
    HTTPXClientInstrumentor().instrument(
        tracer_provider=provider,
        request_hook=_httpx_request_hook,
    )
    RedisInstrumentor().instrument(tracer_provider=provider)
    return TelemetryRuntime(provider=provider, app=app)


@contextmanager
def start_span(
    name: str,
    attributes: Mapping[str, str | int | float | bool] | None = None,
) -> Iterator[Any]:
    tracer = trace.get_tracer(_TRACER_NAME)
    with tracer.start_as_current_span(name, attributes=attributes) as span:
        yield span


def inject_trace_context() -> dict[str, str] | None:
    carrier: dict[str, str] = {}
    _TRACE_PROPAGATOR.inject(carrier)
    return carrier or None


@contextmanager
def remote_trace_context(carrier: Mapping[str, str] | None) -> Iterator[None]:
    if not carrier:
        yield
        return
    token = context.attach(_TRACE_PROPAGATOR.extract(carrier=dict(carrier)))
    try:
        yield
    finally:
        context.detach(token)
