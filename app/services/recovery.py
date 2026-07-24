import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.queue.client import ProcessingQueue
from app.repositories.jobs import JobRepository
from app.services.metrics import ProcessingMetrics
from app.services.retry_policy import retry_delay

logger = logging.getLogger("app.recovery")


class StaleJobRecoveryService:
    def __init__(
        self,
        session: AsyncSession,
        queue: ProcessingQueue,
        settings: Settings,
        metrics: ProcessingMetrics,
    ) -> None:
        self.session = session
        self.queue = queue
        self.settings = settings
        self.metrics = metrics

    async def recover(self) -> int:
        cutoff = datetime.now(UTC) - timedelta(
            seconds=self.settings.job_stale_after_seconds
        )
        stale_jobs = await JobRepository(self.session).stale(cutoff)
        recovered = 0
        for stale in stale_jobs:
            if await self._recover_one(stale.id, cutoff):
                recovered += 1
        return recovered

    async def _recover_one(self, job_id: uuid.UUID, cutoff: datetime) -> bool:
        job = await self.session.get(ProcessingJob, job_id)
        if (
            job is None
            or job.status is not JobStatus.PROCESSING
            or job.heartbeat_at is None
        ):
            return False
        document = await self.session.get(Document, job.document_id)
        if document is None:
            return False
        if job.attempt_count >= job.max_attempts:
            result = await self.session.execute(
                update(ProcessingJob)
                .where(
                    ProcessingJob.id == job.id,
                    ProcessingJob.status == JobStatus.PROCESSING,
                    ProcessingJob.heartbeat_at < cutoff,
                )
                .values(
                    status=JobStatus.FAILED,
                    error_code="STALE_MAX_ATTEMPTS",
                    error_message="The worker stopped before completing the job.",
                    completed_at=datetime.now(UTC),
                    active_key=None,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                await self.session.rollback()
                return False
            document.status = DocumentStatus.FAILED
            document.error_message = "The worker stopped before completing the job."
            await self.session.commit()
            self.metrics.jobs_failed.labels(error_type="STALE_MAX_ATTEMPTS").inc()
            logger.warning(
                "stale_job_failed",
                extra={
                    "event": "stale_job_recovered",
                    "document_id": str(document.id),
                    "job_id": str(job.id),
                    "attempt": job.attempt_count,
                    "outcome": "FAILED",
                },
            )
            return True

        delay = retry_delay(self.settings.job_retry_base_seconds, job.attempt_count)
        queue_job_id = f"{job.id}:recovery:{job.attempt_count}"
        result = await self.session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job.id,
                ProcessingJob.status == JobStatus.PROCESSING,
                ProcessingJob.heartbeat_at < cutoff,
            )
            .values(
                status=JobStatus.RETRY_SCHEDULED,
                error_code="STALE_JOB_RECOVERED",
                error_message="The job was recovered after a worker interruption.",
                next_retry_at=datetime.now(UTC) + timedelta(seconds=delay),
                queue_job_id=queue_job_id,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await self.session.rollback()
            return False
        document.status = DocumentStatus.RECEIVED
        await self.session.commit()
        try:
            queued = await self.queue.enqueue_processing(
                job.id, defer_seconds=delay, queue_job_id=queue_job_id
            )
        except Exception:
            queued = False
        if not queued:
            restored = await self.session.execute(
                update(ProcessingJob)
                .where(
                    ProcessingJob.id == job.id,
                    ProcessingJob.status == JobStatus.RETRY_SCHEDULED,
                )
                .values(
                    status=JobStatus.PROCESSING,
                    heartbeat_at=job.heartbeat_at,
                    next_retry_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            if restored.rowcount == 1:
                document.status = DocumentStatus.PROCESSING
                await self.session.commit()
            return False
        self.metrics.jobs_retried.labels(error_type="STALE_JOB_RECOVERED").inc()
        logger.warning(
            "stale_job_recovered",
            extra={
                "event": "stale_job_recovered",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "attempt": job.attempt_count,
                "outcome": "RETRY_SCHEDULED",
            },
        )
        return True
