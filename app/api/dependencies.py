import logging
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.context import set_actor_context
from app.core.exceptions import (
    AuthenticationRequiredError,
    AuthorizationDeniedError,
    RateLimitExceededError,
)
from app.core.principal import Principal
from app.core.security import TokenValidationError, decode_token
from app.db.session import get_db_session
from app.models.security import UserRole
from app.providers.base import DocumentAIProvider
from app.providers.factory import get_provider
from app.queue.client import ArqQueueClient, ProcessingQueue
from app.repositories.security import UserRepository
from app.services.api_keys import ApiKeyService, InvalidApiKeyError
from app.services.metrics import ProcessingMetrics, metrics
from app.services.rate_limit import RateLimiter, RedisRateLimiter

logger = logging.getLogger("app.authentication")

SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def provider_dependency(settings: SettingsDep) -> DocumentAIProvider:
    return get_provider(settings)


ProviderDep = Annotated[DocumentAIProvider, Depends(provider_dependency)]


@lru_cache
def get_queue_client() -> ArqQueueClient:
    return ArqQueueClient(get_settings())


QueueDep = Annotated[ProcessingQueue, Depends(get_queue_client)]


def get_metrics() -> ProcessingMetrics:
    return metrics


MetricsDep = Annotated[ProcessingMetrics, Depends(get_metrics)]


@lru_cache
def get_rate_limiter() -> RedisRateLimiter:
    return RedisRateLimiter(get_settings())


RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/token",
    auto_error=False,
)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def get_current_principal(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
    bearer_token: Annotated[str | None, Security(oauth2_scheme)] = None,
    raw_api_key: Annotated[str | None, Security(api_key_header)] = None,
) -> Principal:
    if bearer_token and raw_api_key:
        metrics.authentication_failures.labels(reason="ambiguous_credentials").inc()
        raise AuthenticationRequiredError()
    if raw_api_key:
        try:
            api_key = await ApiKeyService(session, settings).authenticate(raw_api_key)
        except InvalidApiKeyError as exc:
            metrics.api_key_authentication_failures.labels(reason="invalid").inc()
            logger.warning(
                "api_key_authentication_failed",
                extra={
                    "event": "api_key_authentication_failed",
                    "outcome": "DENIED",
                    "error_type": "INVALID_API_KEY",
                },
            )
            raise AuthenticationRequiredError() from exc
        principal = Principal(
            actor_type="api_key",
            actor_id=str(api_key.id),
            user_id=api_key.owner_user_id,
            role=api_key.role,
            authentication_method="api_key",
        )
        return _bind_principal(request, principal)
    if bearer_token:
        try:
            claims = decode_token(bearer_token, "access", settings)
        except TokenValidationError as exc:
            metrics.authentication_failures.labels(reason="invalid_token").inc()
            raise AuthenticationRequiredError() from exc
        user = await UserRepository(session).get(claims.sub)
        if user is None or not user.is_active:
            metrics.authentication_failures.labels(reason="inactive_subject").inc()
            raise AuthenticationRequiredError()
        principal = Principal(
            actor_type="user",
            actor_id=str(user.id),
            user_id=user.id,
            role=user.role,
            authentication_method="jwt",
        )
        return _bind_principal(request, principal)
    metrics.authentication_failures.labels(reason="missing_credentials").inc()
    raise AuthenticationRequiredError()


def _bind_principal(request: Request, principal: Principal) -> Principal:
    request.state.principal = principal
    request.state.actor_id = principal.actor_id
    request.state.authentication_method = principal.authentication_method
    set_actor_context(principal.actor_id, principal.authentication_method)
    return principal


async def enforce_anonymous_rate_limit(
    request: Request,
    settings: SettingsDep,
    metrics: MetricsDep,
    rate_limiter: RateLimiterDep,
) -> None:
    source_ip = request.client.host if request.client else "unknown"
    decision = await rate_limiter.check(
        identity_type="anonymous",
        identifier=f"{source_ip}:{request.url.path}",
        limit=settings.rate_limit_anonymous_requests,
    )
    if not decision.allowed:
        metrics.rate_limit_rejections.labels(identity_type="anonymous").inc()
        raise RateLimitExceededError(decision.retry_after)


async def get_rate_limited_principal(
    settings: SettingsDep,
    metrics: MetricsDep,
    rate_limiter: RateLimiterDep,
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    decision = await rate_limiter.check(
        identity_type=principal.actor_type,
        identifier=principal.actor_id,
        limit=settings.rate_limit_authenticated_requests,
    )
    if not decision.allowed:
        metrics.rate_limit_rejections.labels(
            identity_type=principal.actor_type
        ).inc()
        raise RateLimitExceededError(decision.retry_after)
    return principal


def require_roles(*accepted_roles: UserRole):
    accepted = frozenset(accepted_roles)

    async def dependency(
        principal: Annotated[Principal, Depends(get_rate_limited_principal)],
    ) -> Principal:
        if principal.role not in accepted:
            raise AuthorizationDeniedError()
        return principal

    return dependency


async def get_current_user_principal(
    principal: Annotated[Principal, Depends(get_rate_limited_principal)],
) -> Principal:
    if principal.actor_type != "user":
        raise AuthorizationDeniedError()
    return principal


AnonymousRateLimitDep = Annotated[None, Depends(enforce_anonymous_rate_limit)]
PrincipalDep = Annotated[Principal, Depends(get_rate_limited_principal)]
UserPrincipalDep = Annotated[Principal, Depends(get_current_user_principal)]
AdminPrincipalDep = Annotated[
    Principal,
    Depends(require_roles(UserRole.ADMIN)),
]
OperatorPrincipalDep = Annotated[
    Principal,
    Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
]

