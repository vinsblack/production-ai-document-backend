import asyncio
import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_rate_limiter
from app.core.config import Settings, get_settings
from app.db.session import create_engine_and_factory, get_db_session
from app.main import app
from app.models.security import RefreshToken, UserRole
from app.repositories.security import RefreshTokenRepository
from app.services.auth import AuthenticationService
from app.services.rate_limit import FakeRateLimiter

PASSWORD = "Strong-integration-password-123!"
POSTGRES_URL = os.getenv("INTEGRATION_DATABASE_URL")


@pytest.fixture
def integration_settings() -> Settings:
    if POSTGRES_URL is None:
        pytest.skip("INTEGRATION_DATABASE_URL is required for PostgreSQL integration tests")
    return Settings(
        _env_file=None,
        environment="test",
        database_url=POSTGRES_URL,
        redis_url=os.getenv("INTEGRATION_REDIS_URL", "redis://localhost:6379/0"),
        ai_provider="mock",
    )


@pytest.fixture
async def postgres_session_factory(
    integration_settings: Settings,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine, factory = create_engine_and_factory(integration_settings.database_url)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE audit_events, refresh_tokens, users "
                "RESTART IDENTITY CASCADE"
            )
        )
    try:
        yield factory
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "TRUNCATE TABLE audit_events, refresh_tokens, users "
                    "RESTART IDENTITY CASCADE"
                )
            )
        await engine.dispose()


@pytest.fixture
async def postgres_client(
    integration_settings: Settings,
    postgres_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    async def session_override() -> AsyncIterator[AsyncSession]:
        async with postgres_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_settings] = lambda: integration_settings
    app.dependency_overrides[get_rate_limiter] = lambda: FakeRateLimiter(
        integration_settings
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://integration",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


async def test_concurrent_refresh_consumes_token_once(
    postgres_client: AsyncClient,
    postgres_session_factory: async_sessionmaker[AsyncSession],
    integration_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with postgres_session_factory() as session:
        await AuthenticationService(session, integration_settings).create_user(
            "race@example.com",
            PASSWORD,
            role=UserRole.ADMIN,
        )
    login = await postgres_client.post(
        "/api/v1/auth/token",
        data={"username": "race@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200
    raw_refresh_token = login.json()["refresh_token"]

    original_by_digest = RefreshTokenRepository.by_digest
    both_loaded = asyncio.Event()
    arrival_lock = asyncio.Lock()
    arrivals = 0

    async def synchronized_by_digest(
        repository: RefreshTokenRepository, digest: str
    ) -> RefreshToken | None:
        nonlocal arrivals
        token = await original_by_digest(repository, digest)
        async with arrival_lock:
            arrivals += 1
            if arrivals == 2:
                both_loaded.set()
        async with asyncio.timeout(2):
            await both_loaded.wait()
        return token

    monkeypatch.setattr(
        RefreshTokenRepository,
        "by_digest",
        synchronized_by_digest,
    )
    first, second = await asyncio.gather(
        postgres_client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": raw_refresh_token},
        ),
        postgres_client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": raw_refresh_token},
        ),
    )

    assert sorted((first.status_code, second.status_code)) == [200, 401]
    async with postgres_session_factory() as session:
        refresh_tokens = list((await session.scalars(select(RefreshToken))).all())
    assert len(refresh_tokens) == 2
    assert sum(token.revoked_at is None for token in refresh_tokens) == 1
