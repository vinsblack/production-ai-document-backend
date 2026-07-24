import uuid
from typing import Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.core.config import Settings
from app.core.exceptions import QueueUnavailableError
from app.core.telemetry import inject_trace_context


class ProcessingQueue(Protocol):
    async def enqueue_processing(
        self,
        job_id: uuid.UUID,
        *,
        defer_seconds: float = 0,
        queue_job_id: str | None = None,
        correlation_id: str | None = None,
    ) -> bool: ...

    async def enqueue_webhook(
        self,
        document_id: uuid.UUID,
        job_id: uuid.UUID,
        *,
        correlation_id: str | None = None,
    ) -> bool: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


class ArqQueueClient:
    def __init__(self, settings: Settings, redis: ArqRedis | None = None) -> None:
        self.settings = settings
        self._redis = redis
        self._owns_pool = redis is None

    async def _pool(self) -> ArqRedis:
        if self._redis is None:
            try:
                self._redis = await create_pool(RedisSettings.from_dsn(self.settings.redis_url))
            except Exception as exc:
                raise QueueUnavailableError() from exc
        return self._redis

    async def enqueue_processing(
        self,
        job_id: uuid.UUID,
        *,
        defer_seconds: float = 0,
        queue_job_id: str | None = None,
        correlation_id: str | None = None,
    ) -> bool:
        try:
            redis = await self._pool()
            arguments = [str(job_id)]
            trace_context = inject_trace_context()
            if correlation_id is not None or trace_context is not None:
                arguments.extend([correlation_id, trace_context])
            job = await redis.enqueue_job(
                "process_document_job",
                *arguments,
                _job_id=queue_job_id or str(job_id),
                _queue_name=self.settings.job_queue_name,
                _defer_by=defer_seconds or None,
            )
            return job is not None
        except QueueUnavailableError:
            raise
        except Exception as exc:
            raise QueueUnavailableError() from exc

    async def enqueue_webhook(
        self,
        document_id: uuid.UUID,
        job_id: uuid.UUID,
        *,
        correlation_id: str | None = None,
    ) -> bool:
        try:
            redis = await self._pool()
            arguments = [str(document_id), str(job_id)]
            trace_context = inject_trace_context()
            if correlation_id is not None or trace_context is not None:
                arguments.extend([correlation_id, trace_context])
            job = await redis.enqueue_job(
                "deliver_webhook_job",
                *arguments,
                _job_id=f"webhook:{job_id}",
                _queue_name=self.settings.job_queue_name,
            )
            return job is not None
        except QueueUnavailableError:
            raise
        except Exception as exc:
            raise QueueUnavailableError() from exc

    async def ping(self) -> bool:
        try:
            return bool(await (await self._pool()).ping())
        except Exception as exc:
            raise QueueUnavailableError() from exc

    async def close(self) -> None:
        if self._redis is not None and self._owns_pool:
            close = getattr(self._redis, "aclose", None)
            if close is not None:
                await close()
            self._redis = None


class FakeQueueClient:
    def __init__(self) -> None:
        self.processing_jobs: list[tuple[uuid.UUID, float]] = []
        self.processing_queue_job_ids: list[str | None] = []
        self.processing_correlation_ids: list[str | None] = []
        self.webhook_jobs: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.webhook_correlation_ids: list[str | None] = []
        self.available = True

    async def enqueue_processing(
        self,
        job_id: uuid.UUID,
        *,
        defer_seconds: float = 0,
        queue_job_id: str | None = None,
        correlation_id: str | None = None,
    ) -> bool:
        if not self.available:
            raise QueueUnavailableError()
        self.processing_jobs.append((job_id, defer_seconds))
        self.processing_queue_job_ids.append(queue_job_id)
        self.processing_correlation_ids.append(correlation_id)
        return True

    async def enqueue_webhook(
        self,
        document_id: uuid.UUID,
        job_id: uuid.UUID,
        *,
        correlation_id: str | None = None,
    ) -> bool:
        if not self.available:
            raise QueueUnavailableError()
        self.webhook_jobs.append((document_id, job_id))
        self.webhook_correlation_ids.append(correlation_id)
        return True

    async def ping(self) -> bool:
        if not self.available:
            raise QueueUnavailableError()
        return True

    async def close(self) -> None:
        return None
