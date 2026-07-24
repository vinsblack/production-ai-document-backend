import uuid

import pytest

from app.core.config import Settings
from app.core.exceptions import QueueUnavailableError
from app.queue import client as queue_module
from app.queue.client import ArqQueueClient, FakeQueueClient


class EnqueuedJob:
    pass


class FakeArqRedis:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.closed = False

    async def enqueue_job(self, name: str, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        return EnqueuedJob()

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self.closed = True


class FailingArqRedis(FakeArqRedis):
    async def enqueue_job(self, name: str, *args, **kwargs):
        del name, args, kwargs
        raise ConnectionError("redis write failed")


async def test_arq_queue_enqueues_ids_only_and_pings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = FakeArqRedis()

    async def pool(_settings):
        return redis

    monkeypatch.setattr(queue_module, "create_pool", pool)
    client = ArqQueueClient(Settings(environment="test"))
    job_id = uuid.uuid4()
    document_id = uuid.uuid4()
    assert await client.enqueue_processing(job_id)
    assert await client.enqueue_webhook(document_id, job_id)
    assert await client.ping()
    processing = redis.calls[0]
    assert processing[0] == "process_document_job"
    assert processing[1] == (str(job_id),)
    assert processing[2]["_job_id"] == str(job_id)
    webhook = redis.calls[1]
    assert webhook[1] == (str(document_id), str(job_id))
    await client.close()
    assert redis.closed


async def test_arq_queue_maps_connection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failed_pool(_settings):
        raise ConnectionError("offline")

    monkeypatch.setattr(queue_module, "create_pool", failed_pool)
    with pytest.raises(QueueUnavailableError):
        await ArqQueueClient(Settings(environment="test")).ping()


async def test_arq_queue_propagates_correlation_and_trace_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = FakeArqRedis()
    monkeypatch.setattr(
        queue_module,
        "inject_trace_context",
        lambda: {"traceparent": "00-" + ("1" * 32) + "-" + ("2" * 16) + "-01"},
    )
    client = ArqQueueClient(
        Settings(environment="test"),
        redis=redis,  # type: ignore[arg-type]
    )
    job_id = uuid.uuid4()
    document_id = uuid.uuid4()
    await client.enqueue_processing(job_id, correlation_id="correlation-123")
    await client.enqueue_webhook(
        document_id,
        job_id,
        correlation_id="correlation-123",
    )
    assert redis.calls[0][1] == (
        str(job_id),
        "correlation-123",
        {"traceparent": "00-" + ("1" * 32) + "-" + ("2" * 16) + "-01"},
    )
    assert redis.calls[1][1] == (
        str(document_id),
        str(job_id),
        "correlation-123",
        {"traceparent": "00-" + ("1" * 32) + "-" + ("2" * 16) + "-01"},
    )


async def test_arq_queue_maps_enqueue_failures() -> None:
    client = ArqQueueClient(
        Settings(environment="test"),
        redis=FailingArqRedis(),  # type: ignore[arg-type]
    )
    with pytest.raises(QueueUnavailableError):
        await client.enqueue_processing(uuid.uuid4())
    with pytest.raises(QueueUnavailableError):
        await client.enqueue_webhook(uuid.uuid4(), uuid.uuid4())


async def test_fake_queue_records_webhook() -> None:
    queue = FakeQueueClient()
    document_id = uuid.uuid4()
    job_id = uuid.uuid4()
    assert await queue.enqueue_webhook(document_id, job_id)
    assert queue.webhook_jobs == [(document_id, job_id)]


async def test_fake_queue_unavailable_and_cleanup() -> None:
    queue = FakeQueueClient()
    queue.available = False
    with pytest.raises(QueueUnavailableError):
        await queue.enqueue_processing(uuid.uuid4())
    with pytest.raises(QueueUnavailableError):
        await queue.enqueue_webhook(uuid.uuid4(), uuid.uuid4())
    with pytest.raises(QueueUnavailableError):
        await queue.ping()
    assert await queue.close() is None
