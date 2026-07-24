import os

from fastapi import APIRouter, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    generate_latest,
    multiprocess,
)

from app.api.dependencies import MetricsDep

router = APIRouter(tags=["metrics"])


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(metrics: MetricsDep) -> Response:
    registry = metrics.registry
    multiprocess_directory = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if multiprocess_directory:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(
            registry,
            path=multiprocess_directory,
        )
    return Response(
        content=generate_latest(registry),
        media_type=CONTENT_TYPE_LATEST,
    )
