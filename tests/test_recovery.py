import asyncio
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.recovery import StaleJobRecoveryService
from app.services.submission import DocumentSubmissionService


async def processing_job(
    session_factory,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
    *,
    stale: bool,
    exhausted: bool = False,
):
    async with session_factory() as session:
        submitted = await DocumentSubmissionService(
            session, queue, settings, metrics
        ).submit(b"recovery", "invoice.txt", "text/plain")
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        document = await session.get(Document, submitted.document.id)
        assert job and document
        job.status = JobStatus.PROCESSING
        job.attempt_count = job.max_attempts if exhausted else 1
        job.heartbeat_at = datetime.now(UTC) - (
            timedelta(seconds=10) if stale else timedelta(seconds=1)
        )
        document.status = DocumentStatus.PROCESSING
        await session.commit()
    queue.processing_jobs.clear()
    return submitted


async def test_stale_job_is_requeued_idempotently(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await processing_job(
        session_factory, fake_queue, settings, test_metrics, stale=True
    )
    async with session_factory() as session:
        service = StaleJobRecoveryService(
            session, fake_queue, settings, test_metrics
        )
        assert await service.recover() == 1
        assert await service.recover() == 0
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        document = await session.get(Document, submitted.document.id)
        assert job and document
        assert job.status is JobStatus.RETRY_SCHEDULED
        assert document.status is DocumentStatus.RECEIVED
        assert len(fake_queue.processing_jobs) == 1


async def test_stale_job_without_attempts_remaining_fails(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await processing_job(
        session_factory,
        fake_queue,
        settings,
        test_metrics,
        stale=True,
        exhausted=True,
    )
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()
            == 1
        )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        document = await session.get(Document, submitted.document.id)
        assert job and document
        assert job.status is JobStatus.FAILED
        assert job.active_key is None
        assert document.status is DocumentStatus.FAILED


async def test_recent_processing_job_is_not_recovered(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    await processing_job(
        session_factory, fake_queue, settings, test_metrics, stale=False
    )
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()
            == 0
        )


async def test_recovery_queue_failure_restores_processing_state(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted = await processing_job(
        session_factory, fake_queue, settings, test_metrics, stale=True
    )
    fake_queue.available = False
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()
            == 0
        )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job and job.status is JobStatus.PROCESSING


async def test_concurrent_recovery_schedules_only_once(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    await processing_job(
        session_factory, fake_queue, settings, test_metrics, stale=True
    )

    async def recover_once() -> int:
        async with session_factory() as session:
            return await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()

    results = await asyncio.gather(recover_once(), recover_once())
    assert sorted(results) == [0, 1]
    assert len(fake_queue.processing_jobs) == 1
