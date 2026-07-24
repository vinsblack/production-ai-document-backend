from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.context import get_correlation_id
from app.core.exceptions import InvalidWebhookUrlError


def validate_webhook_url(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise InvalidWebhookUrlError() from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or (port is None and ":" in (
        parsed.netloc.rsplit("@", 1)[-1]
    )):
        raise InvalidWebhookUrlError()
    if parsed.username or parsed.password:
        raise InvalidWebhookUrlError()
    return value


class WebhookDeliveryError(Exception):
    pass


class WebhookService:
    def __init__(self, timeout_seconds: float) -> None:
        self.timeout_seconds = timeout_seconds

    async def deliver(self, url: str, payload: dict[str, Any]) -> None:
        try:
            headers = {}
            correlation_id = get_correlation_id()
            if correlation_id is not None:
                headers["X-Correlation-ID"] = correlation_id
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise WebhookDeliveryError("Webhook delivery failed.") from exc
