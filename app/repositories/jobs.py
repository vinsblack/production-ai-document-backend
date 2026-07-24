import uuid
from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.processing_job import ACTIVE_JOB_STATUSES, JobStatus, ProcessingJob


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, job_id: uuid.UUID) -> ProcessingJob | None:
        return await self.session.get(ProcessingJob, job_id)

    async def latest_for_document(self, document_id: uuid.UUID) -> ProcessingJob | None:
        return await self.session.scalar(
            select(ProcessingJob)
            .where(ProcessingJob.document_id == document_id)
            .order_by(ProcessingJob.created_at.desc())
            .limit(1)
        )

    async def active_for_document(self, document_id: uuid.UUID) -> ProcessingJob | None:
        return await self.session.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.document_id == document_id,
                ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
            )
            .order_by(ProcessingJob.created_at.desc())
            .limit(1)
        )

    async def stale_processing(self, cutoff: datetime) -> list[ProcessingJob]:
        query: Select[tuple[ProcessingJob]] = select(ProcessingJob).where(
            ProcessingJob.status == JobStatus.PROCESSING,
            ProcessingJob.heartbeat_at < cutoff,
        )
        return list((await self.session.scalars(query)).all())

    async def stale_queued(self, cutoff: datetime) -> list[ProcessingJob]:
        query: Select[tuple[ProcessingJob]] = select(ProcessingJob).where(
            ProcessingJob.status == JobStatus.QUEUED,
            ProcessingJob.queued_at < cutoff,
        )
        return list((await self.session.scalars(query)).all())

    async def add(self, job: ProcessingJob) -> ProcessingJob:
        self.session.add(job)
        await self.session.flush()
        return job
