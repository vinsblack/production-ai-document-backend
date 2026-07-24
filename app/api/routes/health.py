import asyncio

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.api.dependencies import MetricsDep, QueueDep, SessionDep, SettingsDep
from app.core.exceptions import DependencyUnavailableError
from app.schemas.health import DependencyHealth, HealthStatus

router = APIRouter(tags=["system"])
legacy_router = APIRouter(tags=["system"])


async def _dependency_health(
    session: SessionDep,
    queue: QueueDep,
    metrics: MetricsDep,
    settings: SettingsDep,
) -> dict[str, DependencyHealth]:
    components: dict[str, DependencyHealth] = {}
    try:
        async with asyncio.timeout(settings.health_postgres_timeout_seconds):
            await session.execute(text("SELECT 1"))
    except Exception:
        components["database"] = DependencyHealth(status="unavailable")
        metrics.readiness_failures.labels(dependency="database").inc()
    else:
        components["database"] = DependencyHealth(status="ok")
    try:
        async with asyncio.timeout(settings.health_redis_timeout_seconds):
            await queue.ping()
    except Exception:
        components["redis"] = DependencyHealth(status="unavailable")
        metrics.readiness_failures.labels(dependency="redis").inc()
    else:
        components["redis"] = DependencyHealth(status="ok")
    return components


@router.get("/health/live", response_model=HealthStatus)
async def liveness() -> HealthStatus:
    return HealthStatus(status="alive")


@router.get("/health/ready", response_model=HealthStatus)
async def readiness(
    response: Response,
    session: SessionDep,
    queue: QueueDep,
    metrics: MetricsDep,
    settings: SettingsDep,
) -> HealthStatus:
    components = await _dependency_health(session, queue, metrics, settings)
    ready = all(component.status == "ok" for component in components.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthStatus(
        status="ready" if ready else "not_ready",
        components=components,
    )


@router.get("/health", response_model=HealthStatus)
async def detailed_health(
    response: Response,
    session: SessionDep,
    queue: QueueDep,
    metrics: MetricsDep,
    settings: SettingsDep,
) -> HealthStatus:
    components = await _dependency_health(session, queue, metrics, settings)
    available = sum(component.status == "ok" for component in components.values())
    if available == len(components):
        overall = "healthy"
    elif available:
        overall = "degraded"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    else:
        overall = "unhealthy"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthStatus(status=overall, components=components)


@legacy_router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@legacy_router.get("/ready")
@legacy_router.get("/readiness")
async def ready(
    session: SessionDep,
    queue: QueueDep,
    metrics: MetricsDep,
    settings: SettingsDep,
) -> dict[str, str]:
    components = await _dependency_health(session, queue, metrics, settings)
    if any(component.status != "ok" for component in components.values()):
        raise DependencyUnavailableError()
    return {"status": "ready", "database": "ok", "redis": "ok"}

