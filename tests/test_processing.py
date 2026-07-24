import asyncio

import pytest
from prometheus_client import generate_latest

from app.core.config import Settings
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.providers.mock import MockDocumentAIProvider
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.processing import DocumentProcessor
from app.services.submission import DocumentSubmissionService


async def prepare_job(
    session_factory,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
    content: bytes,
    webhook_url: str | None = None,
):
    async with session_factory() as session:
        return await DocumentSubmissionService(session, queue, settings, metrics).submit(
            content, "invoice.txt", "text/plain", webhook_url
        )


def processor(
    session_factory,
    provider,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
) -> DocumentProcessor:
    return DocumentProcessor(
        session_factory, provider, queue, settings, metrics, "worker-test"
    )


@pytest.mark.parametrize(
    ("marker", "expected_status"),
    [
        (b"VALID_INVOICE", DocumentStatus.COMPLETED),
        (b"INVALID_TOTAL", DocumentStatus.NEEDS_REVIEW),
    ],
)
async def test_worker_completes_deterministic_outcome(
    marker: bytes,
    expected_status: DocumentStatus,
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, marker
    )
    result = await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert result.processed
    assert result.retry_in_seconds is None
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        job = await session.get(ProcessingJob, submitted.job.id)
        assert document and job
        assert document.status is expected_status
        assert document.extraction_result
        assert job.status is JobStatus.COMPLETED
        assert job.attempt_count == 1
        assert job.heartbeat_at is not None
        assert job.active_key is None
    rendered_metrics = generate_latest(test_metrics.registry).decode()
    assert "document_jobs_processing 0.0" in rendered_metrics
    assert f'document_jobs_completed_total{{status="{expected_status.value}"}} 1.0' in (
        rendered_metrics
    )
    assert str(submitted.document.id) not in rendered_metrics


async def test_worker_retries_transient_error_then_succeeds(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        b"TRANSIENT_ERROR_THEN_SUCCESS",
    )
    mock = MockDocumentAIProvider()
    service = processor(
        session_factory, mock, fake_queue, settings, test_metrics
    )
    first = await service.process(submitted.job.id)
    assert first.retry_in_seconds == settings.job_retry_base_seconds
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job and job.status is JobStatus.RETRY_SCHEDULED
        assert job.next_retry_at is not None
    second = await service.process(submitted.job.id)
    assert second.retry_in_seconds is None
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        document = await session.get(Document, submitted.document.id)
        assert job and document
        assert job.attempt_count == 2
        assert job.status is JobStatus.COMPLETED
        assert document.status is DocumentStatus.COMPLETED


async def test_worker_fails_permanent_error_without_retry(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        b"PERMANENT_PROVIDER_ERROR",
    )
    result = await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert result.retry_in_seconds is None
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        document = await session.get(Document, submitted.document.id)
        assert job and document
        assert job.status is JobStatus.FAILED
        assert document.status is DocumentStatus.FAILED
        assert job.error_code == "PROVIDER_INVALID_RESPONSE"


async def test_worker_queues_terminal_success_webhook(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    settings.webhooks_enabled = True
    submitted = await prepare_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        b"VALID_INVOICE",
        "https://callbacks.invalid/documents",
    )
    await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert fake_queue.webhook_jobs == [(submitted.document.id, submitted.job.id)]


async def test_webhook_queue_failure_does_not_undo_completed_document(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    settings.webhooks_enabled = True
    submitted = await prepare_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        b"VALID_INVOICE",
        "https://callbacks.invalid/documents",
    )
    fake_queue.available = False
    result = await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert result.processed
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        assert document and document.status is DocumentStatus.COMPLETED


async def test_worker_queues_terminal_failure_webhook(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    settings.webhooks_enabled = True
    submitted = await prepare_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        b"PERMANENT_PROVIDER_ERROR",
        "https://callbacks.invalid/documents",
    )
    await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert fake_queue.webhook_jobs == [(submitted.document.id, submitted.job.id)]


async def test_missing_document_content_becomes_permanent_failure(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, b"VALID_INVOICE"
    )
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        assert document
        document.content = None
        await session.commit()
    await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        job = await session.get(ProcessingJob, submitted.job.id)
        assert document and job
        assert document.status is DocumentStatus.FAILED
        assert job.error_code == "PROCESSING_ERROR"


async def test_worker_marks_orphaned_job_failed(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, b"VALID_INVOICE"
    )
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        assert document
        await session.delete(document)
        await session.commit()
    result = await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    assert not result.processed
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job and job.status is JobStatus.FAILED
        assert job.error_code == "DOCUMENT_NOT_FOUND"


async def test_worker_fails_after_maximum_attempts(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, b"PROVIDER_TIMEOUT"
    )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job
        job.max_attempts = 1
        await session.commit()
    await processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    ).process(submitted.job.id)
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job and job.status is JobStatus.FAILED
        assert job.attempt_count == 1


async def test_job_timeout_is_retryable(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    class SlowProvider:
        name = "slow"

        async def extract_document(self, content, filename, content_type):
            del content, filename, content_type
            await asyncio.sleep(1)

    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, b"slow"
    )
    settings.job_timeout_seconds = 0.01  # type: ignore[assignment]
    result = await processor(
        session_factory, SlowProvider(), fake_queue, settings, test_metrics
    ).process(submitted.job.id)
    assert result.retry_in_seconds is not None


async def test_terminal_or_missing_job_is_ignored(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    service = processor(
        session_factory,
        MockDocumentAIProvider(),
        fake_queue,
        settings,
        test_metrics,
    )
    missing = await service.process(__import__("uuid").uuid4())
    assert not missing.processed
    submitted = await prepare_job(
        session_factory, fake_queue, settings, test_metrics, b"VALID_INVOICE"
    )
    await service.process(submitted.job.id)
    duplicate = await service.process(submitted.job.id)
    assert not duplicate.processed
