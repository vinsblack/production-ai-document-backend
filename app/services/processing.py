import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.context import bound_context
from app.core.telemetry import start_span
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.providers.base import DocumentAIProvider
from app.queue.client import ProcessingQueue
from app.services.metrics import ProcessingMetrics
from app.services.retry_policy import is_retryable_exception, public_error, retry_delay
from app.services.validation import validate_extraction

logger = logging.getLogger("app.processing")


@dataclass(slots=True)
class ProcessingOutcome:
    processed: bool
    retry_in_seconds: float | None = None


class DocumentProcessor:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        provider: DocumentAIProvider,
        queue: ProcessingQueue,
        settings: Settings,
        metrics: ProcessingMetrics,
        worker_id: str,
    ) -> None:
        self.session_factory = session_factory
        self.provider = provider
        self.queue = queue
        self.settings = settings
        self.metrics = metrics
        self.worker_id = worker_id

    async def process(
        self,
        job_id: uuid.UUID,
        correlation_id: str | None = None,
    ) -> ProcessingOutcome:
        with bound_context(correlation_id=correlation_id):
            return await self._process(job_id)

    async def _process(self, job_id: uuid.UUID) -> ProcessingOutcome:
        with start_span("document.worker.claim", {"job.operation": "claim"}) as span:
            claimed = await self._claim(job_id)
            span.set_attribute(
                "job.claim.outcome",
                "claimed" if claimed is not None else "not_claimed",
            )
        if claimed is None:
            return ProcessingOutcome(processed=False)
        job, document = claimed
        started = time.perf_counter()
        self.metrics.jobs_processing.inc()
        self.metrics.provider_requests.labels(provider=self.provider.name).inc()
        logger.info(
            "job_started",
            extra={
                "event": "job_started",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "provider": self.provider.name,
                "attempt": job.attempt_count,
                "worker_id": self.worker_id,
            },
        )
        try:
            async with asyncio.timeout(self.settings.job_timeout_seconds):
                if document.content is None:
                    raise ValueError("Document content is unavailable.")
                with start_span(
                    "document.ai.extract",
                    {"document.provider": self.provider.name},
                ):
                    candidate = await self.provider.extract_document(
                        document.content, document.filename, document.content_type
                    )
                validation = validate_extraction(
                    candidate, self.settings.validation_tolerance
                )
        except Exception as exc:
            return await self._failure(job.id, document.id, exc)
        finally:
            self.metrics.jobs_processing.dec()
            self.metrics.processing_duration.observe(time.perf_counter() - started)

        with start_span(
            "document.persistence",
            {"persistence.operation": "complete_job"},
        ):
            async with self.session_factory() as session:
                persisted_job = await session.get(ProcessingJob, job.id)
                persisted_document = await session.get(Document, document.id)
                if (
                    persisted_job is None
                    or persisted_document is None
                    or persisted_job.status is not JobStatus.PROCESSING
                ):
                    return ProcessingOutcome(processed=False)
                persisted_document.extraction_result = candidate.model_dump(mode="json")
                persisted_document.validation_result = validation.model_dump(mode="json")
                persisted_document.error_message = None
                persisted_document.status = (
                    DocumentStatus.COMPLETED
                    if validation.is_valid
                    else DocumentStatus.NEEDS_REVIEW
                )
                now = datetime.now(UTC)
                persisted_job.status = JobStatus.COMPLETED
                persisted_job.completed_at = now
                persisted_job.heartbeat_at = now
                persisted_job.next_retry_at = None
                persisted_job.active_key = None
                await session.commit()
                terminal_status = persisted_document.status.value

        self.metrics.jobs_completed.labels(status=terminal_status).inc()
        logger.info(
            "job_completed",
            extra={
                "document_id": str(document.id),
                "job_id": str(job.id),
                "event": "job_completed",
                "provider": self.provider.name,
                "attempt": job.attempt_count,
                "worker_id": self.worker_id,
                "outcome": terminal_status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
        if self.settings.webhooks_enabled and document.webhook_url:
            try:
                queued = await self.queue.enqueue_webhook(
                    document.id,
                    job.id,
                    correlation_id=job.correlation_id,
                )
            except Exception:
                queued = False
            if not queued:
                logger.warning(
                    "webhook_enqueue_skipped",
                    extra={"document_id": str(document.id), "job_id": str(job.id)},
                )
        return ProcessingOutcome(processed=True)

    async def _claim(
        self, job_id: uuid.UUID
    ) -> tuple[ProcessingJob, Document] | None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            result = await session.execute(
                update(ProcessingJob)
                .where(
                    ProcessingJob.id == job_id,
                    ProcessingJob.status.in_(
                        {JobStatus.QUEUED, JobStatus.RETRY_SCHEDULED}
                    ),
                )
                .values(
                    status=JobStatus.PROCESSING,
                    attempt_count=ProcessingJob.attempt_count + 1,
                    started_at=now,
                    heartbeat_at=now,
                    next_retry_at=None,
                    error_code=None,
                    error_message=None,
                )
            )
            if result.rowcount != 1:
                await session.rollback()
                return None
            job = await session.get(ProcessingJob, job_id)
            if job is None:
                await session.rollback()
                return None
            document = await session.get(Document, job.document_id)
            if document is None:
                job.status = JobStatus.FAILED
                job.error_code = "DOCUMENT_NOT_FOUND"
                job.error_message = "The document no longer exists."
                job.completed_at = now
                job.active_key = None
                await session.commit()
                return None
            document.status = DocumentStatus.PROCESSING
            await session.commit()
            return job, document

    async def _failure(
        self, job_id: uuid.UUID, document_id: uuid.UUID, exc: Exception
    ) -> ProcessingOutcome:
        code, message = public_error(exc)
        self.metrics.provider_failures.labels(
            provider=self.provider.name, error_type=code
        ).inc()
        async with self.session_factory() as session:
            job = await session.get(ProcessingJob, job_id)
            document = await session.get(Document, document_id)
            if job is None or document is None or job.status is not JobStatus.PROCESSING:
                return ProcessingOutcome(processed=False)
            retryable = is_retryable_exception(exc)
            if retryable and job.attempt_count < job.max_attempts:
                delay = retry_delay(
                    self.settings.job_retry_base_seconds, job.attempt_count
                )
                job.status = JobStatus.RETRY_SCHEDULED
                job.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
                job.error_code = code
                job.error_message = message
                job.heartbeat_at = datetime.now(UTC)
                document.status = DocumentStatus.RECEIVED
                await session.commit()
                self.metrics.jobs_retried.labels(error_type=code).inc()
                logger.warning(
                    "job_retry_scheduled",
                    extra={
                        "document_id": str(document.id),
                        "job_id": str(job.id),
                        "event": "job_retry_scheduled",
                        "provider": self.provider.name,
                        "attempt": job.attempt_count,
                        "worker_id": self.worker_id,
                        "outcome": "RETRY_SCHEDULED",
                        "retryable": True,
                    },
                )
                return ProcessingOutcome(processed=True, retry_in_seconds=delay)

            now = datetime.now(UTC)
            job.status = JobStatus.FAILED
            job.error_code = code
            job.error_message = message
            job.completed_at = now
            job.heartbeat_at = now
            job.active_key = None
            document.status = DocumentStatus.FAILED
            document.error_message = message
            await session.commit()
            self.metrics.jobs_failed.labels(error_type=code).inc()
            logger.error(
                "job_failed",
                extra={
                    "document_id": str(document.id),
                    "job_id": str(job.id),
                    "event": "job_failed",
                    "provider": self.provider.name,
                    "attempt": job.attempt_count,
                    "worker_id": self.worker_id,
                    "outcome": "FAILED",
                    "retryable": retryable,
                },
            )
        if self.settings.webhooks_enabled and document.webhook_url:
            try:
                await self.queue.enqueue_webhook(
                    document.id,
                    job.id,
                    correlation_id=job.correlation_id,
                )
            except Exception:
                logger.warning(
                    "webhook_enqueue_failed",
                    extra={"document_id": str(document.id), "job_id": str(job.id)},
                )
        return ProcessingOutcome(processed=True)
