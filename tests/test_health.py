import asyncio

from app.db.session import get_db_session
from app.main import app


async def test_root_health_endpoints_are_structured(client) -> None:
    live = await client.get("/health/live")
    ready = await client.get("/health/ready")
    detailed = await client.get("/health")
    assert live.status_code == 200
    assert live.json() == {"status": "alive", "components": None}
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["components"] == {
        "database": {"status": "ok"},
        "redis": {"status": "ok"},
    }
    assert detailed.status_code == 200
    assert detailed.json()["status"] == "healthy"


async def test_liveness_survives_dependency_failure(client, fake_queue) -> None:
    fake_queue.available = False
    live = await client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"


async def test_liveness_never_waits_for_hanging_dependencies(client) -> None:
    previous_override = app.dependency_overrides[get_db_session]
    blocked = asyncio.Event()

    class HangingSession:
        async def execute(self, statement):
            del statement
            await blocked.wait()

    async def hanging_session_override():
        yield HangingSession()

    app.dependency_overrides[get_db_session] = hanging_session_override
    try:
        async with asyncio.timeout(0.1):
            live = await client.get("/health/live")
    finally:
        app.dependency_overrides[get_db_session] = previous_override
    assert live.status_code == 200
    assert live.json()["status"] == "alive"


async def test_health_reports_partial_degradation_without_secrets(
    client,
    fake_queue,
) -> None:
    fake_queue.available = False
    response = await client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert response.json()["components"]["database"]["status"] == "ok"
    assert response.json()["components"]["redis"]["status"] == "unavailable"
    rendered = response.text.casefold()
    assert "redis://" not in rendered
    assert "password" not in rendered


async def test_readiness_reports_database_and_total_failure(client, fake_queue) -> None:
    previous_override = app.dependency_overrides[get_db_session]

    class BrokenSession:
        async def execute(self, statement):
            del statement
            raise ConnectionError("database offline with secret-password")

    async def broken_session_override():
        yield BrokenSession()

    app.dependency_overrides[get_db_session] = broken_session_override
    try:
        database_only = await client.get("/health/ready")
        assert database_only.status_code == 503
        assert database_only.json()["components"]["database"]["status"] == "unavailable"
        assert "secret-password" not in database_only.text
        fake_queue.available = False
        total = await client.get("/health")
    finally:
        app.dependency_overrides[get_db_session] = previous_override
    assert total.status_code == 503
    assert total.json()["status"] == "unhealthy"


async def test_readiness_times_out_hanging_postgres(
    client,
    fake_queue,
    settings,
) -> None:
    del fake_queue
    previous_override = app.dependency_overrides[get_db_session]
    blocked = asyncio.Event()
    settings.health_postgres_timeout_seconds = 0.01

    class HangingSession:
        async def execute(self, statement):
            del statement
            await blocked.wait()

    async def hanging_session_override():
        yield HangingSession()

    app.dependency_overrides[get_db_session] = hanging_session_override
    try:
        async with asyncio.timeout(0.1):
            response = await client.get("/health/ready")
    finally:
        app.dependency_overrides[get_db_session] = previous_override
    assert response.status_code == 503
    assert response.json()["components"] == {
        "database": {"status": "unavailable"},
        "redis": {"status": "ok"},
    }


async def test_readiness_times_out_hanging_redis(
    client,
    fake_queue,
    settings,
    monkeypatch,
) -> None:
    blocked = asyncio.Event()
    settings.health_redis_timeout_seconds = 0.01

    async def hanging_ping() -> bool:
        await blocked.wait()
        return True

    monkeypatch.setattr(fake_queue, "ping", hanging_ping)
    async with asyncio.timeout(0.1):
        response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
