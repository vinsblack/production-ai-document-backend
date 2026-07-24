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
from app.services.audit import AuditRecord, AuditService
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
        now = datetime.now(UTC)
        queued_cutoff = now - timedelta(
            seconds=self.settings.job_queued_stale_after_seconds
        )
        processing_cutoff = now - timedelta(
            seconds=self.settings.job_stale_after_seconds
        )
        repository = JobRepository(self.session)
        stale_queued = await repository.stale_queued(queued_cutoff)
        stale_processing = await repository.stale_processing(processing_cutoff)
        recovered = 0
        for stale in stale_queued:
            if await self._recover_queued(stale.id):
                recovered += 1
        for stale in stale_processing:
            if await self._recover_processing(stale.id, processing_cutoff):
                recovered += 1
        return recovered

    async def _recover_queued(self, job_id: uuid.UUID) -> bool:
        job = await self.session.get(ProcessingJob, job_id)
        if (
            job is None
            or job.status is not JobStatus.QUEUED
            or job.queued_at is None
        ):
            return False
        document = await self.session.get(Document, job.document_id)
        if document is None:
            return False

        previous_queued_at = job.queued_at
        previous_queue_job_id = job.queue_job_id
        claim_time = datetime.now(UTC)
        queue_job_id = self._queued_recovery_id(job.id, previous_queue_job_id)
        result = await self.session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job.id,
                ProcessingJob.status == JobStatus.QUEUED,
                ProcessingJob.queued_at == previous_queued_at,
                ProcessingJob.queue_job_id == previous_queue_job_id,
            )
            .values(
                queued_at=claim_time,
                queue_job_id=queue_job_id,
                error_code="STALE_QUEUED_RECOVERY",
                error_message="The queued job was reclaimed for delivery.",
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await self.session.rollback()
            return False
        await self.session.commit()

        try:
            queued = await self.queue.enqueue_processing(
                job.id,
                queue_job_id=queue_job_id,
                correlation_id=job.correlation_id,
            )
        except Exception:
            queued = False
        if not queued:
            restored = await self.session.execute(
                update(ProcessingJob)
                .where(
                    ProcessingJob.id == job.id,
                    ProcessingJob.status == JobStatus.QUEUED,
                    ProcessingJob.queued_at == claim_time,
                    ProcessingJob.queue_job_id == queue_job_id,
                )
                .values(
                    queued_at=previous_queued_at,
                    error_code="QUEUED_RECOVERY_ENQUEUE_FAILED",
                    error_message="The processing queue is unavailable.",
                )
                .execution_options(synchronize_session=False)
            )
            if restored.rowcount == 1:
                await self.session.commit()
            else:
                await self.session.rollback()
            logger.warning(
                "stale_queued_job_enqueue_failed",
                extra={
                    "event": "stale_queued_job_enqueue_failed",
                    "document_id": str(document.id),
                    "job_id": str(job.id),
                    "correlation_id": job.correlation_id,
                    "attempt": job.attempt_count,
                    "outcome": "QUEUED",
                    "retryable": True,
                },
            )
            await self._audit(job, "failure", "QUEUED_ENQUEUE_FAILED")
            return False

        self.metrics.jobs_retried.labels(error_type="STALE_QUEUED").inc()
        logger.warning(
            "stale_queued_job_recovered",
            extra={
                "event": "stale_queued_job_recovered",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "correlation_id": job.correlation_id,
                "attempt": job.attempt_count,
                "outcome": "QUEUED",
            },
        )
        await self._audit(job, "success", "QUEUED")
        return True

    @staticmethod
    def _queued_recovery_id(
        job_id: uuid.UUID, previous_queue_job_id: str | None
    ) -> str:
        seed = previous_queue_job_id or str(job_id)
        return f"queued-recovery:{uuid.uuid5(job_id, seed)}"

    async def _recover_processing(
        self, job_id: uuid.UUID, cutoff: datetime
    ) -> bool:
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
                    "correlation_id": job.correlation_id,
                    "attempt": job.attempt_count,
                    "outcome": "FAILED",
                },
            )
            await self._audit(job, "success", "FAILED_MAX_ATTEMPTS")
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
                job.id,
                defer_seconds=delay,
                queue_job_id=queue_job_id,
                correlation_id=job.correlation_id,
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
            await self._audit(job, "failure", "PROCESSING_ENQUEUE_FAILED")
            return False
        self.metrics.jobs_retried.labels(error_type="STALE_JOB_RECOVERED").inc()
        logger.warning(
            "stale_job_recovered",
            extra={
                "event": "stale_job_recovered",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "correlation_id": job.correlation_id,
                "attempt": job.attempt_count,
                "outcome": "RETRY_SCHEDULED",
            },
        )
        await self._audit(job, "success", "RETRY_SCHEDULED")
        return True

    async def _audit(
        self,
        job: ProcessingJob,
        result: str,
        outcome: str,
    ) -> None:
        await AuditService(self.session, self.metrics).record(
            AuditRecord(
                actor_type="system",
                authentication_method="internal",
                action="job.stale_recovery",
                result=result,
                target_type="processing_job",
                target_id=str(job.id),
                correlation_id=job.correlation_id,
                metadata={"outcome": outcome},
            )
        )
