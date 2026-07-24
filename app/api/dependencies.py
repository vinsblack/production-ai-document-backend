from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.providers.base import DocumentAIProvider
from app.providers.factory import get_provider
from app.queue.client import ArqQueueClient, ProcessingQueue
from app.services.metrics import ProcessingMetrics, metrics

SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def provider_dependency(settings: SettingsDep) -> DocumentAIProvider:
    return get_provider(settings)


ProviderDep = Annotated[DocumentAIProvider, Depends(provider_dependency)]


@lru_cache
def get_queue_client() -> ArqQueueClient:
    return ArqQueueClient(get_settings())


QueueDep = Annotated[ProcessingQueue, Depends(get_queue_client)]


def get_metrics() -> ProcessingMetrics:
    return metrics


MetricsDep = Annotated[ProcessingMetrics, Depends(get_metrics)]

