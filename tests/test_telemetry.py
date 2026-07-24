import httpx
from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.telemetry import (
    configure_telemetry,
    inject_trace_context,
    remote_trace_context,
    sanitize_url,
    start_span,
)


def test_url_sanitization_removes_sensitive_query_and_fragment() -> None:
    assert (
        sanitize_url("https://provider.example/v1/path-secret?key=secret#token")
        == "https://provider.example"
    )


async def test_telemetry_is_optional_and_exports_sanitized_distributed_spans() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    assert configure_telemetry(Settings(_env_file=None), engine) is None

    exporter = InMemorySpanExporter()
    application = FastAPI()

    @application.get("/probe")
    async def probe() -> dict[str, bool]:
        transport = httpx.MockTransport(lambda _: httpx.Response(200))
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(
                "https://provider.example/hooks/path-secret?api_key=provider-secret"
            )
        return {"ok": True}

    settings = Settings(_env_file=None, otel_tracing_enabled=True)
    runtime = configure_telemetry(
        settings,
        engine,
        app=application,
        span_exporter=exporter,
    )
    assert runtime is not None

    tracer = trace.get_tracer("tests")
    with tracer.start_as_current_span("api-parent") as parent:
        carrier = inject_trace_context()
    assert carrier and carrier["traceparent"]

    with remote_trace_context(carrier):
        with start_span("worker-child"):
            pass

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/probe?access_token=request-secret")
    assert response.status_code == 200

    runtime.provider.force_flush()
    spans = exporter.get_finished_spans()
    child = next(span for span in spans if span.name == "worker-child")
    assert child.context.trace_id == parent.context.trace_id
    serialized_attributes = " ".join(
        str(value)
        for span in spans
        for value in (span.attributes or {}).values()
    )
    assert "provider-secret" not in serialized_attributes
    assert "path-secret" not in serialized_attributes
    assert "request-secret" not in serialized_attributes

    runtime.shutdown()
    await engine.dispose()
