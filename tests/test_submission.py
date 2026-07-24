import asyncio

import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.core.exceptions import (
    InvalidWebhookUrlError,
    QueueUnavailableError,
    RetryNotAllowedError,
)
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.submission import DocumentSubmissionService


async def submit_once(
    session_factory,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
    content: bytes = b"VALID_INVOICE",
):
    async with session_factory() as session:
        return await DocumentSubmissionService(
            session, queue, settings, metrics
        ).submit(content, "invoice.txt", "text/plain")


async def test_submission_persists_document_and_job(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    result = await submit_once(session_factory, fake_queue, settings, test_metrics)
    assert result.cached is False
    assert result.document.status is DocumentStatus.RECEIVED
    assert result.job is not None
    assert result.job.status is JobStatus.QUEUED
    assert fake_queue.processing_jobs == [(result.job.id, 0)]


async def test_submission_reuses_terminal_document_without_new_job(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    first = await submit_once(session_factory, fake_queue, settings, test_metrics)
    async with session_factory() as session:
        document = await session.get(Document, first.document.id)
        job = await session.get(ProcessingJob, first.job.id)
        assert document and job
        document.status = DocumentStatus.COMPLETED
        job.status = JobStatus.COMPLETED
        job.active_key = None
        await session.commit()

    second = await submit_once(session_factory, fake_queue, settings, test_metrics)
    assert second.cached is True
    assert second.document.id == first.document.id
    assert second.job is None
    assert len(fake_queue.processing_jobs) == 1


async def test_concurrent_duplicate_submissions_create_one_document_and_job(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    first, second = await asyncio.gather(
        submit_once(session_factory, fake_queue, settings, test_metrics, b"same bytes"),
        submit_once(session_factory, fake_queue, settings, test_metrics, b"same bytes"),
    )
    assert first.document.id == second.document.id
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Document)) == 1
        assert await session.scalar(select(func.count()).select_from(ProcessingJob)) == 1
    assert len(fake_queue.processing_jobs) == 1


async def test_enqueue_failure_remains_recoverable_in_database(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    fake_queue.available = False
    with pytest.raises(QueueUnavailableError):
        await submit_once(session_factory, fake_queue, settings, test_metrics)
    async with session_factory() as session:
        document = await session.scalar(select(Document))
        job = await session.scalar(select(ProcessingJob))
        assert document and job
        assert document.status is DocumentStatus.RECEIVED
        assert document.error_message is None
        assert job.status is JobStatus.QUEUED
        assert job.attempt_count == 0
        assert job.error_code == "QUEUE_ENQUEUE_DEFERRED"
        assert job.active_key == str(document.id)


async def test_manual_retry_creates_new_job_and_blocks_duplicate(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await submit_once(session_factory, fake_queue, settings, test_metrics)
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        old_job = await session.get(ProcessingJob, submitted.job.id)
        assert document and old_job
        document.status = DocumentStatus.FAILED
        old_job.status = JobStatus.FAILED
        old_job.active_key = None
        await session.commit()

    async with session_factory() as session:
        service = DocumentSubmissionService(session, fake_queue, settings, test_metrics)
        retried = await service.retry(submitted.document.id)
        assert retried.job is not None
        assert retried.job.id != submitted.job.id
        with pytest.raises(RetryNotAllowedError):
            await service.retry(submitted.document.id)


async def test_retry_rejects_non_failed_document(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await submit_once(session_factory, fake_queue, settings, test_metrics)
    async with session_factory() as session:
        with pytest.raises(RetryNotAllowedError):
            await DocumentSubmissionService(
                session, fake_queue, settings, test_metrics
            ).retry(submitted.document.id)


async def test_retry_rejects_failed_document_with_active_job(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await submit_once(session_factory, fake_queue, settings, test_metrics)
    async with session_factory() as session:
        document = await session.get(Document, submitted.document.id)
        assert document
        document.status = DocumentStatus.FAILED
        await session.commit()
    async with session_factory() as session:
        with pytest.raises(RetryNotAllowedError, match="already active"):
            await DocumentSubmissionService(
                session, fake_queue, settings, test_metrics
            ).retry(submitted.document.id)


async def test_submission_validates_webhook_url(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    async with session_factory() as session:
        service = DocumentSubmissionService(session, fake_queue, settings, test_metrics)
        with pytest.raises(InvalidWebhookUrlError):
            await service.submit(
                b"webhook",
                "invoice.txt",
                "text/plain",
                "file:///etc/passwd",
            )
