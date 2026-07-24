from fastapi import APIRouter
from sqlalchemy import text

from app.api.dependencies import QueueDep, SessionDep
from app.core.exceptions import DependencyUnavailableError

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
@router.get("/readiness")
async def ready(session: SessionDep, queue: QueueDep) -> dict[str, str]:
    try:
        await session.execute(text("SELECT 1"))
        await queue.ping()
    except Exception as exc:
        raise DependencyUnavailableError() from exc
    return {"status": "ready", "database": "ok", "redis": "ok"}

