import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: str | None
    authentication_method: str | None
    action: str
    target_type: str | None
    target_id: str | None
    result: str
    correlation_id: str | None
    source_ip: str | None
    event_metadata: dict[str, Any] | None
    created_at: datetime


class AuditEventList(BaseModel):
    items: list[AuditEventRead]
