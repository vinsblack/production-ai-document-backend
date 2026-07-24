import uuid
from dataclasses import dataclass
from typing import Literal

from app.models.security import UserRole


@dataclass(frozen=True, slots=True)
class Principal:
    actor_type: Literal["user", "api_key"]
    actor_id: str
    user_id: uuid.UUID
    role: UserRole
    authentication_method: Literal["jwt", "api_key"]
