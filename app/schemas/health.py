from typing import Literal

from pydantic import BaseModel


class DependencyHealth(BaseModel):
    status: Literal["ok", "unavailable"]


class HealthStatus(BaseModel):
    status: Literal["alive", "ready", "not_ready", "healthy", "degraded", "unhealthy"]
    components: dict[str, DependencyHealth] | None = None
