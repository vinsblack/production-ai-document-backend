import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from app.api.dependencies import AdminPrincipalDep, MetricsDep, SessionDep, SettingsDep
from app.core.exceptions import ApiKeyNotFoundDomainError
from app.repositories.security import ApiKeyRepository
from app.schemas.api_key import ApiKeyCreate, ApiKeyCreated, ApiKeyList, ApiKeyRead
from app.services.api_keys import ApiKeyNotFoundError, ApiKeyService
from app.services.audit import AuditRecord, AuditService

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


def _audit_context(request: Request) -> tuple[str | None, str | None]:
    correlation_id = getattr(
        request.state,
        "correlation_id",
        getattr(request.state, "request_id", None),
    )
    return correlation_id, request.client.host if request.client else None


@router.post("", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: ApiKeyCreate,
    request: Request,
    principal: AdminPrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
) -> ApiKeyCreated:
    owner_user_id = payload.owner_user_id or principal.user_id
    try:
        created = await ApiKeyService(session, settings).create(
            owner_user_id=owner_user_id,
            name=payload.name,
            role=payload.role,
        )
    except ApiKeyNotFoundError as exc:
        raise ApiKeyNotFoundDomainError() from exc
    correlation_id, source_ip = _audit_context(request)
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type=principal.actor_type,
            actor_id=principal.actor_id,
            authentication_method=principal.authentication_method,
            action="api_key.create",
            result="success",
            target_type="api_key",
            target_id=str(created.model.id),
            correlation_id=correlation_id,
            source_ip=source_ip,
            metadata={"role": created.model.role.value},
        )
    )
    return ApiKeyCreated(
        **ApiKeyRead.model_validate(created.model).model_dump(),
        api_key=created.raw_key,
    )


@router.get("", response_model=ApiKeyList)
async def list_api_keys(
    _: AdminPrincipalDep,
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> ApiKeyList:
    items = await ApiKeyRepository(session).list(offset, limit)
    return ApiKeyList(items=[ApiKeyRead.model_validate(item) for item in items])


@router.post("/{key_id}/revoke", response_model=ApiKeyRead)
async def revoke_api_key(
    key_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
) -> ApiKeyRead:
    try:
        api_key = await ApiKeyService(session, settings).revoke(key_id)
    except ApiKeyNotFoundError as exc:
        raise ApiKeyNotFoundDomainError() from exc
    correlation_id, source_ip = _audit_context(request)
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type=principal.actor_type,
            actor_id=principal.actor_id,
            authentication_method=principal.authentication_method,
            action="api_key.revoke",
            result="success",
            target_type="api_key",
            target_id=str(api_key.id),
            correlation_id=correlation_id,
            source_ip=source_ip,
        )
    )
    return ApiKeyRead.model_validate(api_key)
