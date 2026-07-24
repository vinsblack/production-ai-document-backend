import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    DocumentNotFoundError,
    QueueUnavailableError,
    RetryNotAllowedError,
)
from app.core.telemetry import start_span
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob
from app.queue.client import ProcessingQueue
from app.repositories.documents import DocumentRepository
from app.repositories.jobs import JobRepository
from app.services.metrics import ProcessingMetrics
from app.services.webhooks import validate_webhook_url

logger = logging.getLogger("app.submission")


@dataclass(slots=True)
class SubmissionResult:
    document: Document
    job: ProcessingJob | None
    cached: bool


class DocumentSubmissionService:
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
        self.documents = DocumentRepository(session)
        self.jobs = JobRepository(session)

    async def submit(
        self,
        content: bytes,
        filename: str,
        content_type: str,
        webhook_url: str | None = None,
        correlation_id: str | None = None,
    ) -> SubmissionResult:
        self.metrics.documents_uploaded.inc()
        digest = hashlib.sha256(content).hexdigest()
        existing = await self.documents.get_by_sha256(digest)
        if existing is not None:
            logger.info(
                "document_deduplicated",
                extra={
                    "event": "document_deduplicated",
                    "document_id": str(existing.id),
                    "provider": existing.provider,
                },
            )
            return await self._cached(existing)

        document_id = uuid.uuid4()
        job_id = uuid.uuid4()
        now = datetime.now(UTC)
        document = Document(
            id=document_id,
            filename=filename,
            content_type=content_type,
            size_bytes=len(content),
            sha256=digest,
            status=DocumentStatus.RECEIVED,
            provider=self.settings.ai_provider,
            content=content,
            webhook_url=validate_webhook_url(webhook_url),
        )
        job = ProcessingJob(
            id=job_id,
            document_id=document_id,
            queue_job_id=str(job_id),
            correlation_id=correlation_id,
            active_key=str(document_id),
            status=JobStatus.QUEUED,
            attempt_count=0,
            max_attempts=self.settings.job_max_attempts,
            queued_at=now,
        )
        with start_span(
            "document.accepted",
            {"document.provider": self.settings.ai_provider},
        ):
            self.session.add_all([document, job])
            try:
                await self.session.commit()
            except IntegrityError:
                await self.session.rollback()
                existing = await self.documents.get_by_sha256(digest)
                if existing is None:
                    raise
                logger.info(
                    "document_deduplicated",
                    extra={
                        "event": "document_deduplicated",
                        "document_id": str(existing.id),
                        "provider": existing.provider,
                    },
                )
                return await self._cached(existing)

        try:
            with start_span(
                "document.job.queued",
                {"queue.operation": "enqueue", "document.provider": document.provider},
            ):
                queued = await self.queue.enqueue_processing(
                    job.id,
                    correlation_id=correlation_id,
                )
            if not queued:
                raise QueueUnavailableError()
        except Exception as exc:
            await self._mark_enqueue_deferred(document.id, job.id)
            if isinstance(exc, QueueUnavailableError):
                raise
            raise QueueUnavailableError() from exc
        self.metrics.jobs_queued.inc()
        logger.info(
            "job_queued",
            extra={
                "event": "job_queued",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "provider": document.provider,
            },
        )
        return SubmissionResult(document=document, job=job, cached=False)

    async def retry(
        self,
        document_id: uuid.UUID,
        correlation_id: str | None = None,
    ) -> SubmissionResult:
        document = await self.documents.get(document_id)
        if document is None:
            raise DocumentNotFoundError()
        if document.status is not DocumentStatus.FAILED:
            raise RetryNotAllowedError()
        if await self.jobs.active_for_document(document.id) is not None:
            raise RetryNotAllowedError("A processing job is already active.")

        job_id = uuid.uuid4()
        job = ProcessingJob(
            id=job_id,
            document_id=document.id,
            queue_job_id=str(job_id),
            correlation_id=correlation_id,
            active_key=str(document.id),
            status=JobStatus.QUEUED,
            attempt_count=0,
            max_attempts=self.settings.job_max_attempts,
            queued_at=datetime.now(UTC),
        )
        document.status = DocumentStatus.RECEIVED
        document.error_message = None
        self.session.add(job)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise RetryNotAllowedError("A processing job is already active.") from exc
        try:
            with start_span(
                "document.job.queued",
                {"queue.operation": "retry", "document.provider": document.provider},
            ):
                if not await self.queue.enqueue_processing(
                    job.id,
                    correlation_id=correlation_id,
                ):
                    raise QueueUnavailableError()
        except Exception as exc:
            await self._mark_enqueue_deferred(document.id, job.id)
            if isinstance(exc, QueueUnavailableError):
                raise
            raise QueueUnavailableError() from exc
        self.metrics.jobs_queued.inc()
        logger.info(
            "job_queued",
            extra={
                "event": "job_queued",
                "document_id": str(document.id),
                "job_id": str(job.id),
                "provider": document.provider,
            },
        )
        return SubmissionResult(document=document, job=job, cached=False)

    async def _cached(self, document: Document) -> SubmissionResult:
        self.metrics.documents_deduplicated.inc()
        job = await self.jobs.active_for_document(document.id)
        if job is None and document.status not in {
            DocumentStatus.COMPLETED,
            DocumentStatus.NEEDS_REVIEW,
        }:
            job = await self.jobs.latest_for_document(document.id)
        return SubmissionResult(document=document, job=job, cached=True)

    async def _mark_enqueue_deferred(
        self, document_id: uuid.UUID, job_id: uuid.UUID
    ) -> None:
        document = await self.documents.get(document_id)
        job = await self.jobs.get(job_id)
        if document is not None:
            document.status = DocumentStatus.RECEIVED
            document.error_message = None
        if job is not None:
            job.status = JobStatus.QUEUED
            job.error_code = "QUEUE_ENQUEUE_DEFERRED"
            job.error_message = "Queue delivery will be retried by stale-job recovery."
        await self.session.commit()
        logger.warning(
            "job_enqueue_deferred",
            extra={
                "event": "job_enqueue_deferred",
                "document_id": str(document_id),
                "job_id": str(job_id),
                "provider": document.provider if document is not None else None,
                "outcome": "QUEUED",
                "retryable": True,
            },
        )
