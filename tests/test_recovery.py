import asyncio
from datetime import UTC, datetime, timedelta

from prometheus_client import generate_latest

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
    queue.processing_queue_job_ids.clear()
    queue.processing_correlation_ids.clear()
    return submitted


async def queued_job(
    session_factory,
    queue: FakeQueueClient,
    settings: Settings,
    metrics: ProcessingMetrics,
    *,
    stale: bool,
):
    async with session_factory() as session:
        submitted = await DocumentSubmissionService(
            session, queue, settings, metrics
        ).submit(b"queued-recovery", "invoice.txt", "text/plain")
    queued_at = datetime.now(UTC) - (
        timedelta(seconds=10) if stale else timedelta(seconds=1)
    )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job
        job.queued_at = queued_at
        await session.commit()
    queue.processing_jobs.clear()
    queue.processing_queue_job_ids.clear()
    queue.processing_correlation_ids.clear()
    return submitted, queued_at


async def test_stale_queued_job_is_reenqueued_without_starting_attempt(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted, previous_queued_at = await queued_job(
        session_factory, fake_queue, settings, test_metrics, stale=True
    )
    previous_queue_job_id = submitted.job.queue_job_id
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
        assert job.status is JobStatus.QUEUED
        assert job.attempt_count == 0
        assert job.queued_at > previous_queued_at.replace(tzinfo=None)
        assert job.queue_job_id != previous_queue_job_id
        assert job.queue_job_id == fake_queue.processing_queue_job_ids[0]
        assert document.status is DocumentStatus.RECEIVED
    assert fake_queue.processing_jobs == [(submitted.job.id, 0)]
    rendered_metrics = generate_latest(test_metrics.registry).decode()
    assert (
        'document_jobs_retried_total{error_type="STALE_QUEUED"} 1.0'
        in rendered_metrics
    )


async def test_recent_queued_job_is_not_recovered(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted, _ = await queued_job(
        session_factory, fake_queue, settings, test_metrics, stale=False
    )
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()
            == 0
        )
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job and job.attempt_count == 0
    assert fake_queue.processing_jobs == []


async def test_repeated_queued_recovery_is_idempotent(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    await queued_job(
        session_factory, fake_queue, settings, test_metrics, stale=True
    )
    async with session_factory() as session:
        service = StaleJobRecoveryService(
            session, fake_queue, settings, test_metrics
        )
        assert await service.recover() == 1
        assert await service.recover() == 0
    assert len(fake_queue.processing_jobs) == 1


async def test_concurrent_queued_recovery_enqueues_only_once(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    await queued_job(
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


async def test_queued_recovery_redis_failure_remains_recoverable(
    session_factory,
    fake_queue: FakeQueueClient,
    settings: Settings,
    test_metrics: ProcessingMetrics,
) -> None:
    submitted, previous_queued_at = await queued_job(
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
        document = await session.get(Document, submitted.document.id)
        assert job and document
        failed_queue_job_id = job.queue_job_id
        assert job.status is JobStatus.QUEUED
        assert job.queued_at == previous_queued_at.replace(tzinfo=None)
        assert job.attempt_count == 0
        assert job.error_code == "QUEUED_RECOVERY_ENQUEUE_FAILED"
        assert document.status is DocumentStatus.RECEIVED

    fake_queue.available = True
    async with session_factory() as session:
        assert (
            await StaleJobRecoveryService(
                session, fake_queue, settings, test_metrics
            ).recover()
            == 1
        )
    async with session_factory() as session:
        job = await session.get(ProcessingJob, submitted.job.id)
        assert job
        assert job.queue_job_id != failed_queue_job_id
        assert job.attempt_count == 0
        assert job.queue_job_id == fake_queue.processing_queue_job_ids[0]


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
