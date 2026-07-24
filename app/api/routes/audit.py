from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import AdminPrincipalDep, SessionDep
from app.repositories.security import AuditRepository
from app.schemas.audit import AuditEventList, AuditEventRead

router = APIRouter(prefix="/audit-events", tags=["audit"])


@router.get("", response_model=AuditEventList)
async def list_audit_events(
    _: AdminPrincipalDep,
    session: SessionDep,
    action: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> AuditEventList:
    items = await AuditRepository(session).list(action=action, limit=limit)
    return AuditEventList(
        items=[AuditEventRead.model_validate(item) for item in items]
    )
