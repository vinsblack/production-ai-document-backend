import logging
import socket
import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

from arq import Retry, cron
from arq.connections import RedisSettings
from arq.worker import func, run_worker
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.context import bound_context
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry, remote_trace_context, start_span
from app.db.session import create_engine_and_factory
from app.models.document import Document
from app.models.processing_job import ProcessingJob
from app.providers.factory import get_provider
from app.queue.client import ArqQueueClient
from app.services.metrics import metrics
from app.services.processing import DocumentProcessor
from app.services.recovery import StaleJobRecoveryService
from app.services.webhooks import WebhookDeliveryError, WebhookService

logger = logging.getLogger("app.worker")


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    engine, session_factory = create_engine_and_factory(settings.database_url)
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    queue = ArqQueueClient(settings, ctx["redis"])
    ctx.update(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        worker_id=worker_id,
        queue=queue,
        processor=DocumentProcessor(
            session_factory,
            get_provider(settings),
            queue,
            settings,
            metrics,
            worker_id,
        ),
    )
    ctx["telemetry_runtime"] = configure_telemetry(settings, engine)
    await worker_heartbeat(ctx)


async def shutdown(ctx: dict[str, Any]) -> None:
    if ctx.get("telemetry_runtime") is not None:
        ctx["telemetry_runtime"].shutdown()
    await ctx["engine"].dispose()


async def worker_heartbeat(ctx: dict[str, Any]) -> None:
    settings: Settings = ctx["settings"]
    worker_id: str = ctx["worker_id"]
    await ctx["redis"].setex(
        f"workers:{worker_id}:heartbeat",
        settings.worker_health_ttl_seconds,
        datetime.now(UTC).isoformat(),
    )


async def process_document_job(
    ctx: dict[str, Any],
    job_id: str,
    correlation_id: str | None = None,
    trace_context: dict[str, str] | None = None,
) -> None:
    with remote_trace_context(trace_context):
        with start_span("document.process", {"job.operation": "process"}):
            with bound_context(correlation_id=correlation_id):
                outcome = await ctx["processor"].process(
                    uuid.UUID(job_id),
                    correlation_id=correlation_id,
                )
    if outcome.retry_in_seconds is not None:
        raise Retry(defer=outcome.retry_in_seconds)


async def recover_stale_jobs_job(ctx: dict[str, Any]) -> None:
    with start_span("document.recovery", {"job.operation": "recover"}):
        session_factory: async_sessionmaker[AsyncSession] = ctx["session_factory"]
        async with session_factory() as session:
            recovered = await StaleJobRecoveryService(
                session,
                ctx["queue"],
                ctx["settings"],
                metrics,
            ).recover()
    if recovered:
        logger.warning(
            "stale_job_recovered",
            extra={
                "event": "stale_job_recovered",
                "worker_id": ctx["worker_id"],
                "outcome": f"{recovered}_recovered",
            },
        )


async def deliver_webhook_job(
    ctx: dict[str, Any],
    document_id: str,
    job_id: str,
    correlation_id: str | None = None,
    trace_context: dict[str, str] | None = None,
) -> None:
    with remote_trace_context(trace_context):
        with start_span("document.webhook.deliver", {"job.operation": "webhook"}):
            with bound_context(correlation_id=correlation_id):
                await _deliver_webhook_job(ctx, document_id, job_id)


async def _deliver_webhook_job(
    ctx: dict[str, Any], document_id: str, job_id: str
) -> None:
    settings: Settings = ctx["settings"]
    session_factory: async_sessionmaker[AsyncSession] = ctx["session_factory"]
    async with session_factory() as session:
        document = await session.get(Document, uuid.UUID(document_id))
        job = await session.get(ProcessingJob, uuid.UUID(job_id))
        if document is None or job is None or not document.webhook_url:
            return
        payload = {
            "event": f"document.{document.status.value.lower()}",
            "document_id": str(document.id),
            "job_id": str(job.id),
            "status": document.status.value,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        webhook_url = document.webhook_url
    try:
        await WebhookService(settings.webhook_timeout_seconds).deliver(
            webhook_url, payload
        )
    except WebhookDeliveryError:
        metrics.webhook_failures.labels(error_type="DELIVERY_ERROR").inc()
        if ctx.get("job_try", 1) < settings.webhook_max_attempts:
            raise Retry(defer=2 ** (ctx.get("job_try", 1) - 1)) from None
        logger.warning(
            "webhook_failed",
            extra={
                "event": "webhook_failed",
                "document_id": document_id,
                "job_id": job_id,
                "outcome": "FAILED",
            },
        )
        return
    metrics.webhook_deliveries.inc()
    logger.info(
        "webhook_delivered",
        extra={
            "event": "webhook_delivered",
            "document_id": document_id,
            "job_id": job_id,
            "outcome": "DELIVERED",
        },
    )


settings = get_settings()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        process_document_job,
        func(deliver_webhook_job, max_tries=settings.webhook_max_attempts),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(worker_heartbeat, second={0, 10, 20, 30, 40, 50}),
        cron(recover_stale_jobs_job, minute=None, second=5),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = settings.job_queue_name
    max_tries = settings.job_max_attempts
    job_timeout = settings.job_timeout_seconds
    health_check_interval = min(30, settings.worker_health_ttl_seconds // 2)
    health_check_key = "workers:arq:health"
    log_results = False


if __name__ == "__main__":
    run_worker(WorkerSettings)
