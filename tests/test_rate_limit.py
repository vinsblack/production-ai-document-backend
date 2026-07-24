from unittest.mock import AsyncMock

from prometheus_client import generate_latest

from app.models.security import UserRole
from app.services.auth import AuthenticationService
from app.services.rate_limit import RedisRateLimiter

PASSWORD = "Strong-test-password-123!"


async def create_login(anonymous_client, session_factory, settings) -> str:
    async with session_factory() as session:
        await AuthenticationService(session, settings).create_user(
            "ratelimit@example.com",
            PASSWORD,
            UserRole.ADMIN,
        )
    response = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "ratelimit@example.com", "password": PASSWORD},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


async def test_anonymous_rate_limit_returns_retry_metadata(
    anonymous_client,
    settings,
    test_metrics,
) -> None:
    settings.rate_limit_anonymous_requests = 2
    for _ in range(2):
        response = await anonymous_client.post(
            "/api/v1/auth/token",
            data={"username": "missing@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401
    rejected = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "missing@example.com", "password": "wrong-password"},
    )
    assert rejected.status_code == 429
    assert int(rejected.headers["retry-after"]) > 0
    assert rejected.json()["error"]["details"]["retry_after"] > 0
    rendered = generate_latest(test_metrics.registry).decode()
    assert 'rate_limit_rejections_total{identity_type="anonymous"} 1.0' in rendered


async def test_authenticated_user_and_api_key_are_rate_limited_separately(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    settings.rate_limit_authenticated_requests = 1
    token = await create_login(anonymous_client, session_factory, settings)
    headers = {"Authorization": f"Bearer {token}"}
    created = await anonymous_client.post(
        "/api/v1/api-keys",
        headers=headers,
        json={"name": "rate-limited-service", "role": "service"},
    )
    assert created.status_code == 201

    # The administrative key creation consumed the user's single global request.
    first = await anonymous_client.get("/api/v1/documents", headers=headers)
    assert first.status_code == 429

    # The API key has a separate identity bucket from its owner.
    api_key_headers = {"X-API-Key": created.json()["api_key"]}
    key_first = await anonymous_client.get(
        "/api/v1/jobs/00000000-0000-0000-0000-000000000000",
        headers=api_key_headers,
    )
    key_second = await anonymous_client.get(
        "/api/v1/jobs/00000000-0000-0000-0000-000000000000",
        headers=api_key_headers,
    )
    assert key_first.status_code == 404
    assert key_second.status_code == 429


async def test_rate_limit_redis_failure_policy_is_explicit(
    anonymous_client,
    settings,
    fake_rate_limiter,
) -> None:
    fake_rate_limiter.available = False
    settings.rate_limit_fail_open = True
    allowed = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "missing@example.com", "password": "wrong-password"},
    )
    assert allowed.status_code == 401

    settings.rate_limit_fail_open = False
    denied = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "missing@example.com", "password": "wrong-password"},
    )
    assert denied.status_code == 429


async def test_redis_rate_limit_key_is_namespaced_and_hashed(settings) -> None:
    redis = AsyncMock()
    redis.eval.return_value = [1, settings.rate_limit_window_seconds]
    limiter = RedisRateLimiter(settings, redis=redis)
    decision = await limiter.check(
        identity_type="anonymous",
        identifier="127.0.0.1:/api/v1/auth/token",
        limit=10,
    )
    assert decision.allowed
    key = redis.eval.await_args.args[2]
    assert key.startswith("rate-limit:test:anonymous:")
    assert "127.0.0.1" not in key


async def test_redis_rate_limiter_honors_backend_failure_policy(settings) -> None:
    redis = AsyncMock()
    redis.eval.side_effect = ConnectionError("redis unavailable")
    limiter = RedisRateLimiter(settings, redis=redis)

    settings.rate_limit_fail_open = True
    allowed = await limiter.check(
        identity_type="user",
        identifier="opaque-user",
        limit=1,
    )
    assert allowed.allowed is True

    settings.rate_limit_fail_open = False
    denied = await limiter.check(
        identity_type="user",
        identifier="opaque-user",
        limit=1,
    )
    assert denied.allowed is False
    assert denied.retry_after == settings.rate_limit_window_seconds
