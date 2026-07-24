import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.security import UserRole


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: UserRole = UserRole.SERVICE
    owner_user_id: uuid.UUID | None = None


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_user_id: uuid.UUID
    name: str
    prefix: str
    role: UserRole
    is_active: bool
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyRead):
    api_key: str


class ApiKeyList(BaseModel):
    items: list[ApiKeyRead]
