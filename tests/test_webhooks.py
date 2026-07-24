from typing import Any

import httpx
import pytest

from app.core.exceptions import InvalidWebhookUrlError
from app.services import webhooks
from app.services.webhooks import (
    WebhookDeliveryError,
    WebhookService,
    validate_webhook_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.example.com/events",
        "http://hooks.example.com:8080/events",
    ],
)
def test_valid_webhook_url(url: str) -> None:
    assert validate_webhook_url(url) == url
    assert validate_webhook_url(None) is None


@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp/callback",
        "ftp://example.com/callback",
        "https:///missing-host",
        "https://user:password@example.com/callback",
        "https://example.com:invalid/callback",
    ],
)
def test_invalid_webhook_url(url: str) -> None:
    with pytest.raises(InvalidWebhookUrlError):
        validate_webhook_url(url)


class FakeWebhookResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://hooks.example.com")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError("failed", request=request, response=response)


class FakeWebhookClient:
    status_code = 204
    observed_timeout: float | None = None
    observed_follow_redirects: bool | None = None
    observed_payload: dict[str, Any] | None = None
    observed_headers: dict[str, str] | None = None

    def __init__(self, timeout: float, follow_redirects: bool) -> None:
        type(self).observed_timeout = timeout
        type(self).observed_follow_redirects = follow_redirects

    async def __aenter__(self) -> "FakeWebhookClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(
        self,
        url: str,
        json: dict[str, Any],
        headers: dict[str, str],
    ) -> FakeWebhookResponse:
        del url
        type(self).observed_payload = json
        type(self).observed_headers = headers
        return FakeWebhookResponse(self.status_code)


async def test_webhook_delivery_uses_timeout_and_disables_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    FakeWebhookClient.status_code = 204
    monkeypatch.setattr(webhooks.httpx, "AsyncClient", FakeWebhookClient)
    await WebhookService(3.5).deliver(
        "https://hooks.example.com", {"event": "document.completed"}
    )
    assert FakeWebhookClient.observed_timeout == 3.5
    assert FakeWebhookClient.observed_follow_redirects is False
    assert FakeWebhookClient.observed_payload == {"event": "document.completed"}


async def test_webhook_http_failure_is_mapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    FakeWebhookClient.status_code = 500
    monkeypatch.setattr(webhooks.httpx, "AsyncClient", FakeWebhookClient)
    with pytest.raises(WebhookDeliveryError):
        await WebhookService(2).deliver("https://hooks.example.com", {})
