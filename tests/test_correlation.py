import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

from app.core.context import bound_context, get_actor_id, get_correlation_id
from app.core.logging import JsonFormatter
from app.db.session import get_db_session
from app.main import app
from app.models.processing_job import ProcessingJob
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.processing import ProcessingOutcome
from app.services.recovery import StaleJobRecoveryService
from app.services.submission import DocumentSubmissionService
from app.services.webhooks import WebhookService
from app.workers import document_worker


async def test_generated_and_accepted_correlation_id(client) -> None:
    generated = await client.get("/api/v1/health")
    generated_id = generated.headers["x-correlation-id"]
    assert generated_id
    assert generated.headers["x-request-id"] == generated_id

    accepted = await client.get(
        "/api/v1/health",
        headers={"X-Correlation-ID": "client-trace-123"},
    )
    assert accepted.headers["x-correlation-id"] == "client-trace-123"
    assert accepted.headers["x-request-id"] == "client-trace-123"

    replaced = await client.get(
        "/api/v1/health",
        headers={"X-Correlation-ID": "invalid correlation value"},
    )
    assert replaced.headers["x-correlation-id"] != "invalid correlation value"


async def test_concurrent_request_correlation_isolation(client) -> None:
    original_override = app.dependency_overrides[get_db_session]
    both_inside_dependency = asyncio.Event()
    arrival_lock = asyncio.Lock()
    observed_contexts: list[str | None] = []
    arrivals = 0

    async def synchronized_session_override():
        nonlocal arrivals
        async for session in original_override():
            observed_contexts.append(get_correlation_id())
            async with arrival_lock:
                arrivals += 1
                if arrivals == 2:
                    both_inside_dependency.set()
            async with asyncio.timeout(1):
                await both_inside_dependency.wait()
            yield session

    app.dependency_overrides[get_db_session] = synchronized_session_override
    try:
        first, second = await asyncio.gather(
            client.get(
                "/health/ready",
                headers={"X-Correlation-ID": "trace-one"},
            ),
            client.get(
                "/health/ready",
                headers={"X-Correlation-ID": "trace-two"},
            ),
        )
    finally:
        app.dependency_overrides[get_db_session] = original_override

    assert first.headers["x-correlation-id"] == "trace-one"
    assert second.headers["x-correlation-id"] == "trace-two"
    assert sorted(observed_contexts) == ["trace-one", "trace-two"]
    assert get_correlation_id() is None


def test_structured_logging_context_and_secret_redaction() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        "app.test",
        logging.INFO,
        __file__,
        1,
        "Authorization=Bearer secret.jwt.value api_key=pdoc_0123456789ab_secret",
        (),
        None,
    )
    with bound_context(
        correlation_id="log-trace",
        actor_id="actor-123",
        authentication_method="jwt",
    ):
        payload = json.loads(formatter.format(record))
    assert payload["correlation_id"] == "log-trace"
    assert payload["actor_id"] == "actor-123"
    assert payload["authentication_method"] == "jwt"
    assert "secret.jwt.value" not in payload["message"]
    assert "pdoc_0123456789ab_secret" not in payload["message"]

    with bound_context(actor_id="outer-actor"):
        with bound_context(actor_id=None):
            assert get_actor_id() is None
        assert get_actor_id() == "outer-actor"
    assert get_actor_id() is None


async def test_submission_persists_and_queues_correlation(
    client,
    session_factory,
    fake_queue: FakeQueueClient,
) -> None:
    response = await client.post(
        "/api/v1/documents",
        headers={"X-Correlation-ID": "submission-trace"},
        files={"file": ("invoice.txt", b"correlation", "text/plain")},
    )
    assert response.status_code == 202
    async with session_factory() as session:
        job = await session.get(ProcessingJob, uuid.UUID(response.json()["job_id"]))
        assert job and job.correlation_id == "submission-trace"
    assert fake_queue.processing_correlation_ids == ["submission-trace"]


async def test_worker_restores_correlation_context() -> None:
    observed: list[str | None] = []

    async def process(*args, **kwargs):
        del args
        observed.append(get_correlation_id())
        assert kwargs["correlation_id"] == "worker-trace"
        return ProcessingOutcome(processed=True)

    processor = Mock()
    processor.process = process
    await document_worker.process_document_job(
        {"processor": processor},
        "e33e8bc6-04d1-4809-9d15-94cf0741703e",
        "worker-trace",
    )
    assert observed == ["worker-trace"]
    assert get_correlation_id() is None


async def test_recovery_requeues_persisted_correlation(
    session_factory,
    fake_queue: FakeQueueClient,
    settings,
    test_metrics: ProcessingMetrics,
) -> None:
    async with session_factory() as session:
        submitted = await DocumentSubmissionService(
            session,
            fake_queue,
            settings,
            test_metrics,
        ).submit(
            b"correlation-recovery",
            "invoice.txt",
            "text/plain",
            correlation_id="recovery-trace",
        )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job
        job.queued_at = datetime.now(UTC) - timedelta(seconds=10)
        await session.commit()
    fake_queue.processing_jobs.clear()
    fake_queue.processing_queue_job_ids.clear()
    fake_queue.processing_correlation_ids.clear()
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session,
                fake_queue,
                settings,
                test_metrics,
            ).recover()
            == 1
        )
    assert fake_queue.processing_correlation_ids == ["recovery-trace"]


async def test_webhook_propagates_correlation_header(monkeypatch) -> None:
    response = Mock()
    response.raise_for_status.return_value = None
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.__aexit__.return_value = None
    client.post.return_value = response
    monkeypatch.setattr(
        "app.services.webhooks.httpx.AsyncClient",
        lambda **kwargs: client,
    )
    with bound_context(correlation_id="webhook-trace"):
        await WebhookService(2).deliver("https://hooks.example.com", {"event": "done"})
    assert client.post.await_args.kwargs["headers"] == {
        "X-Correlation-ID": "webhook-trace"
    }
