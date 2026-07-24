import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm

from app.api.dependencies import (
    AnonymousRateLimitDep,
    MetricsDep,
    SessionDep,
    SettingsDep,
    UserPrincipalDep,
)
from app.core.exceptions import AuthenticationRequiredError
from app.models.security import User
from app.schemas.auth import RefreshTokenRequest, TokenPair, UserRead
from app.services.audit import AuditRecord, AuditService
from app.services.auth import AuthenticationService, InvalidCredentialsError, IssuedTokenPair

router = APIRouter(prefix="/auth", tags=["authentication"])
logger = logging.getLogger("app.authentication")


def _token_response(pair: IssuedTokenPair) -> TokenPair:
    return TokenPair(
        access_token=pair.access.value,
        refresh_token=pair.refresh.value,
        access_expires_at=pair.access.expires_at,
        refresh_expires_at=pair.refresh.expires_at,
    )


def _request_context(request: Request) -> tuple[str | None, str | None]:
    correlation_id = getattr(
        request.state,
        "correlation_id",
        getattr(request.state, "request_id", None),
    )
    source_ip = request.client.host if request.client else None
    return correlation_id, source_ip


@router.post("/token", response_model=TokenPair)
async def login(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
    _rate_limit: AnonymousRateLimitDep,
) -> TokenPair:
    service = AuthenticationService(session, settings)
    correlation_id, source_ip = _request_context(request)
    try:
        user = await service.authenticate(form.username, form.password)
    except InvalidCredentialsError as exc:
        metrics.authentication_failures.labels(reason="invalid_credentials").inc()
        await AuditService(session, metrics).record(
            AuditRecord(
                actor_type="anonymous",
                action="auth.login",
                result="failure",
                correlation_id=correlation_id,
                source_ip=source_ip,
            )
        )
        logger.warning(
            "login_failed",
            extra={
                "event": "login_failed",
                "outcome": "DENIED",
                "error_type": "INVALID_CREDENTIALS",
            },
        )
        raise AuthenticationRequiredError("Invalid email or password.") from exc

    pair = await service.issue_tokens(user)
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type="user",
            actor_id=str(user.id),
            authentication_method="password",
            action="auth.login",
            result="success",
            target_type="user",
            target_id=str(user.id),
            correlation_id=correlation_id,
            source_ip=source_ip,
        )
    )
    logger.info(
        "login_succeeded",
        extra={
            "event": "login_succeeded",
            "actor_id": str(user.id),
            "outcome": "SUCCESS",
        },
    )
    return _token_response(pair)


@router.post("/refresh", response_model=TokenPair)
async def refresh_access_token(
    payload: RefreshTokenRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
    _rate_limit: AnonymousRateLimitDep,
) -> TokenPair:
    correlation_id, source_ip = _request_context(request)
    try:
        user, pair = await AuthenticationService(session, settings).rotate_refresh_token(
            payload.refresh_token
        )
    except InvalidCredentialsError as exc:
        metrics.authentication_failures.labels(reason="invalid_refresh_token").inc()
        await AuditService(session, metrics).record(
            AuditRecord(
                actor_type="anonymous",
                action="auth.refresh",
                result="failure",
                correlation_id=correlation_id,
                source_ip=source_ip,
            )
        )
        raise AuthenticationRequiredError("The refresh token is invalid.") from exc
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type="user",
            actor_id=str(user.id),
            authentication_method="refresh_token",
            action="auth.refresh",
            result="success",
            target_type="user",
            target_id=str(user.id),
            correlation_id=correlation_id,
            source_ip=source_ip,
        )
    )
    return _token_response(pair)


@router.get("/me", response_model=UserRead)
async def current_user(principal: UserPrincipalDep, session: SessionDep) -> UserRead:
    user = await session.get(User, principal.user_id)
    if user is None or not user.is_active:
        raise AuthenticationRequiredError()
    return UserRead.model_validate(user)
