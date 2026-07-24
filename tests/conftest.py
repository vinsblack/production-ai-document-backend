import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_principal,
    get_metrics,
    get_queue_client,
    get_rate_limiter,
)
from app.core.config import Settings, get_settings
from app.core.principal import Principal
from app.db.base import Base
from app.db.session import create_engine_and_factory, get_db_session
from app.main import app
from app.models.security import UserRole
from app.queue.client import FakeQueueClient
from app.services.metrics import ProcessingMetrics
from app.services.rate_limit import FakeRateLimiter


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    return Settings(
        environment="test",
        database_url=database_url,
        ai_provider="mock",
        max_upload_size_mb=1,
        job_retry_base_seconds=0.01,
        job_timeout_seconds=2,
        job_queued_stale_after_seconds=5,
        job_stale_after_seconds=5,
    )


@pytest.fixture
def fake_queue() -> FakeQueueClient:
    return FakeQueueClient()


@pytest.fixture
def test_metrics() -> ProcessingMetrics:
    return ProcessingMetrics()


@pytest.fixture
def fake_rate_limiter(settings: Settings) -> FakeRateLimiter:
    return FakeRateLimiter(settings)


@pytest.fixture
async def session_factory(settings: Settings):
    database_url = settings.database_url
    engine, factory = create_engine_and_factory(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield factory
    await engine.dispose()


@pytest.fixture
async def anonymous_client(
    settings: Settings,
    session_factory,
    fake_queue: FakeQueueClient,
    test_metrics: ProcessingMetrics,
    fake_rate_limiter: FakeRateLimiter,
) -> AsyncIterator[AsyncClient]:
    async def session_override() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_queue_client] = lambda: fake_queue
    app.dependency_overrides[get_metrics] = lambda: test_metrics
    app.dependency_overrides[get_rate_limiter] = lambda: fake_rate_limiter
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
async def client(anonymous_client: AsyncClient) -> AsyncIterator[AsyncClient]:
    principal = Principal(
        actor_type="user",
        actor_id=str(uuid.uuid4()),
        user_id=uuid.uuid4(),
        role=UserRole.ADMIN,
        authentication_method="jwt",
    )
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        yield anonymous_client
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

