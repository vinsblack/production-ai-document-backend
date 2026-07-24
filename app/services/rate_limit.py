import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis

from app.core.config import Settings

logger = logging.getLogger("app.rate_limit")

RATE_LIMIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int


class RateLimiter(Protocol):
    async def check(
        self,
        *,
        identity_type: str,
        identifier: str,
        limit: int,
    ) -> RateLimitDecision: ...

    async def close(self) -> None: ...


class RedisRateLimiter:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None = None,
    ) -> None:
        self.settings = settings
        self.redis = redis or Redis.from_url(settings.redis_url, decode_responses=True)
        self._owns_client = redis is None

    async def check(
        self,
        *,
        identity_type: str,
        identifier: str,
        limit: int,
    ) -> RateLimitDecision:
        window = self.settings.rate_limit_window_seconds
        bucket = int(time.time()) // window
        identity_digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]
        key = (
            f"rate-limit:{self.settings.environment}:{identity_type}:"
            f"{identity_digest}:{bucket}"
        )
        try:
            result = await self.redis.eval(RATE_LIMIT_SCRIPT, 1, key, window + 1)
            count, ttl = int(result[0]), max(1, int(result[1]))
        except Exception:
            logger.warning(
                "rate_limit_backend_unavailable",
                extra={
                    "event": "rate_limit_backend_unavailable",
                    "identity_type": identity_type,
                    "outcome": (
                        "ALLOWED"
                        if self.settings.rate_limit_fail_open
                        else "DENIED"
                    ),
                    "error_type": "REDIS_UNAVAILABLE",
                },
            )
            return RateLimitDecision(
                allowed=self.settings.rate_limit_fail_open,
                retry_after=window,
            )
        return RateLimitDecision(allowed=count <= limit, retry_after=ttl)

    async def close(self) -> None:
        if self._owns_client:
            await self.redis.aclose()


class FakeRateLimiter:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.counts: dict[tuple[str, str], int] = {}
        self.available = True

    async def check(
        self,
        *,
        identity_type: str,
        identifier: str,
        limit: int,
    ) -> RateLimitDecision:
        if not self.available:
            return RateLimitDecision(
                allowed=self.settings.rate_limit_fail_open,
                retry_after=self.settings.rate_limit_window_seconds,
            )
        key = (identity_type, identifier)
        count = self.counts.get(key, 0) + 1
        self.counts[key] = count
        return RateLimitDecision(
            allowed=count <= limit,
            retry_after=self.settings.rate_limit_window_seconds,
        )

    async def close(self) -> None:
        return None
