import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.security import AuditEvent
from app.services.metrics import ProcessingMetrics

logger = logging.getLogger("app.audit")


@dataclass(frozen=True, slots=True)
class AuditRecord:
    actor_type: str
    action: str
    result: str
    actor_id: str | None = None
    authentication_method: str | None = None
    target_type: str | None = None
    target_id: str | None = None
    correlation_id: str | None = None
    source_ip: str | None = None
    metadata: dict[str, Any] | None = None


class AuditService:
    def __init__(self, session: AsyncSession, metrics: ProcessingMetrics) -> None:
        self.session = session
        self.metrics = metrics

    async def record(self, record: AuditRecord) -> bool:
        self.session.add(
            AuditEvent(
                actor_type=record.actor_type,
                actor_id=record.actor_id,
                authentication_method=record.authentication_method,
                action=record.action,
                target_type=record.target_type,
                target_id=record.target_id,
                result=record.result,
                correlation_id=record.correlation_id,
                source_ip=record.source_ip,
                event_metadata=record.metadata,
            )
        )
        try:
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            self.metrics.audit_write_failures.inc()
            logger.exception(
                "audit_write_failed",
                extra={
                    "event": "audit_write_failed",
                    "outcome": "FAILED",
                    "error_type": "DATABASE_ERROR",
                    "action": record.action,
                },
            )
            return False
        return True
