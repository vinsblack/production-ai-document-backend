import uuid
from unittest.mock import AsyncMock

import pytest
from arq import Retry

from app.core.config import Settings
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.processing import ProcessingOutcome
from app.services.submission import DocumentSubmissionService
from app.services.webhooks import WebhookDeliveryError
from app.workers import document_worker


class WorkerRedis:
    def __init__(self) -> None:
        self.values: dict[str, tuple[int, str]] = {}

    async def setex(self, key: str, ttl: int, value: str) -> None:
        self.values[key] = (ttl, value)


async def test_worker_startup_heartbeat_and_shutdown(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    redis = WorkerRedis()
    monkeypatch.setattr(document_worker, "get_settings", lambda: settings)
    ctx = {"redis": redis}
    await document_worker.startup(ctx)
    assert ctx["worker_id"]
    assert ctx["processor"]
    heartbeat_key = f"workers:{ctx['worker_id']}:heartbeat"
    assert redis.values[heartbeat_key][0] == settings.worker_health_ttl_seconds
    await document_worker.worker_heartbeat(ctx)
    await document_worker.shutdown(ctx)


async def test_process_document_job_raises_arq_retry() -> None:
    processor = AsyncMock()
    processor.process.return_value = ProcessingOutcome(
        processed=True, retry_in_seconds=1.25
    )
    with pytest.raises(Retry):
        await document_worker.process_document_job(
            {"processor": processor}, str(uuid.uuid4())
        )
    processor.process.return_value = ProcessingOutcome(processed=True)
    await document_worker.process_document_job(
        {"processor": processor}, str(uuid.uuid4())
    )


async def test_recovery_worker_task(
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
) -> None:
    recovery = AsyncMock()
    recovery.recover.return_value = 2
    monkeypatch.setattr(
        document_worker,
        "StaleJobRecoveryService",
        lambda *args, **kwargs: recovery,
    )
    await document_worker.recover_stale_jobs_job(
        {
            "session_factory": session_factory,
            "queue": fake_queue,
            "settings": settings,
            "worker_id": "worker-test",
        }
    )
    recovery.recover.assert_awaited_once()


async def webhook_record(
    session_factory,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
):
    async with session_factory() as session:
        submitted = await DocumentSubmissionService(
            session, queue, settings, metrics
        ).submit(
            b"webhook-worker",
            "invoice.txt",
            "text/plain",
            "https://hooks.example.com/events",
        )
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        job = await session.get(ProcessingJob, submitted.job.id)
        assert document and job
        document.status = DocumentStatus.COMPLETED
        job.status = JobStatus.COMPLETED
        job.active_key = None
        await session.commit()
    return submitted


async def test_webhook_worker_delivers_payload(
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await webhook_record(
        session_factory, fake_queue, settings, test_metrics
    )
    deliver = AsyncMock()
    monkeypatch.setattr(
        document_worker.WebhookService,
        "deliver",
        deliver,
    )
    await document_worker.deliver_webhook_job(
        {
            "settings": settings,
            "session_factory": session_factory,
            "job_try": 1,
        },
        str(submitted.document.id),
        str(submitted.job.id),
    )
    payload = deliver.await_args.args[1]
    assert payload["event"] == "document.completed"
    assert payload["document_id"] == str(submitted.document.id)


async def test_webhook_worker_retries_then_stops(
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await webhook_record(
        session_factory, fake_queue, settings, test_metrics
    )
    monkeypatch.setattr(
        document_worker.WebhookService,
        "deliver",
        AsyncMock(side_effect=WebhookDeliveryError()),
    )
    ctx = {
        "settings": settings,
        "session_factory": session_factory,
        "job_try": 1,
    }
    with pytest.raises(Retry):
        await document_worker.deliver_webhook_job(
            ctx, str(submitted.document.id), str(submitted.job.id)
        )
    ctx["job_try"] = settings.webhook_max_attempts
    await document_worker.deliver_webhook_job(
        ctx, str(submitted.document.id), str(submitted.job.id)
    )


async def test_webhook_worker_ignores_missing_record(
    session_factory, settings: Settings
) -> None:
    await document_worker.deliver_webhook_job(
        {"settings": settings, "session_factory": session_factory},
        str(uuid.uuid4()),
        str(uuid.uuid4()),
    )

