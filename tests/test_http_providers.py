import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from test_text_extraction import build_pdf

from app.core.exceptions import (
    DocumentTextExtractionError,
    ProviderAuthError,
    ProviderExecutionError,
    ProviderInvalidResponseError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers import http as provider_http
from app.providers.http import AnthropicProvider, GeminiProvider, OpenAIProvider, _post_json
from app.schemas.extraction import ExtractionCandidate, LineItem


def candidate_json() -> str:
    return ExtractionCandidate(
        document_type="invoice",
        invoice_number="INV-SYNTH-HTTP",
        invoice_date=date(2026, 2, 2),
        supplier="Synthetic Supplier",
        customer="Synthetic Customer",
        currency="EUR",
        subtotal=Decimal("10.00"),
        tax=Decimal("2.20"),
        total=Decimal("12.20"),
        line_items=[
            LineItem(
                description="Synthetic item",
                quantity=Decimal("1"),
                unit_price=Decimal("10.00"),
                total=Decimal("10.00"),
            )
        ],
        confidence=Decimal("0.90"),
    ).model_dump_json()


@pytest.mark.parametrize(
    ("provider", "response", "expected_url_fragment", "expected_headers"),
    [
        (
            OpenAIProvider("openai-key", "openai-model", 12.0),
            {"choices": [{"message": {"content": candidate_json()}}]},
            "api.openai.com",
            {"Authorization": "Bearer openai-key"},
        ),
        (
            AnthropicProvider("anthropic-key", "anthropic-model", 13.0),
            {"content": [{"text": candidate_json()}]},
            "api.anthropic.com",
            {"x-api-key": "anthropic-key", "anthropic-version": "2023-06-01"},
        ),
        (
            GeminiProvider("gemini-key", "gemini-model", 14.0),
            {"candidates": [{"content": {"parts": [{"text": candidate_json()}]}}]},
            "gemini-model:generateContent",
            {"x-goog-api-key": "gemini-key"},
        ),
    ],
)
async def test_http_provider_parses_response_and_builds_request(
    monkeypatch: pytest.MonkeyPatch,
    provider: OpenAIProvider | AnthropicProvider | GeminiProvider,
    response: dict[str, Any],
    expected_url_fragment: str,
    expected_headers: dict[str, str],
) -> None:
    post_json = AsyncMock(return_value=response)
    monkeypatch.setattr(provider_http, "_post_json", post_json)

    result = await provider.extract_document(b"synthetic invoice", "invoice.txt", "text/plain")

    assert result.invoice_number == "INV-SYNTH-HTTP"
    url, payload, headers, timeout = post_json.await_args.args
    assert expected_url_fragment in url
    assert headers == expected_headers
    assert timeout == provider.timeout_seconds
    if isinstance(provider, OpenAIProvider):
        assert payload["response_format"] == {"type": "json_object"}
    elif isinstance(provider, AnthropicProvider):
        assert payload["system"] == provider_http.SYSTEM_PROMPT
    else:
        assert payload["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.parametrize(
    ("provider", "response"),
    [
        (OpenAIProvider("key", "model", 1), {}),
        (AnthropicProvider("key", "model", 1), {"content": []}),
        (GeminiProvider("key", "model", 1), {"candidates": None}),
    ],
)
async def test_http_provider_maps_missing_fields_to_domain_error(
    monkeypatch: pytest.MonkeyPatch,
    provider: OpenAIProvider | AnthropicProvider | GeminiProvider,
    response: dict[str, Any],
) -> None:
    monkeypatch.setattr(provider_http, "_post_json", AsyncMock(return_value=response))
    with pytest.raises(ProviderExecutionError):
        await provider.extract_document(b"synthetic", "invoice.txt", "text/plain")


async def test_http_provider_maps_invalid_candidate_to_domain_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = {"choices": [{"message": {"content": '{"not": "an invoice"}'}}]}
    monkeypatch.setattr(provider_http, "_post_json", AsyncMock(return_value=response))
    provider = OpenAIProvider("key", "model", 1)
    with pytest.raises(ProviderExecutionError):
        await provider.extract_document(b"synthetic", "invoice.txt", "text/plain")


class FakeResponse:
    def __init__(
        self,
        data: dict[str, Any] | None = None,
        *,
        status_code: int = 200,
        json_error: bool = False,
    ) -> None:
        self.data = data or {"ok": True}
        self.status_code = status_code
        self.json_error = json_error

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://provider.invalid")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError("unavailable", request=request, response=response)

    def json(self) -> dict[str, Any]:
        if self.json_error:
            raise json.JSONDecodeError("invalid", "not-json", 0)
        return self.data


class FakeAsyncClient:
    response = FakeResponse()
    post_error: Exception | None = None
    observed_timeout: float | None = None

    def __init__(self, timeout: float) -> None:
        type(self).observed_timeout = timeout

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> FakeResponse:
        del url, json, headers
        if self.post_error:
            raise self.post_error
        return self.response


async def test_post_json_uses_explicit_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeAsyncClient.response = FakeResponse({"result": "ok"})
    FakeAsyncClient.post_error = None
    monkeypatch.setattr(provider_http.httpx, "AsyncClient", FakeAsyncClient)

    result = await _post_json("https://provider.invalid", {}, {}, 17.5)

    assert result == {"result": "ok"}
    assert FakeAsyncClient.observed_timeout == 17.5


@pytest.mark.parametrize(
    ("response", "post_error", "expected_error"),
    [
        (FakeResponse(), httpx.TimeoutException("timed out"), ProviderTimeoutError),
        (FakeResponse(status_code=429), None, ProviderRateLimitedError),
        (FakeResponse(status_code=503), None, ProviderUnavailableError),
        (FakeResponse(status_code=401), None, ProviderAuthError),
        (FakeResponse(status_code=400), None, ProviderExecutionError),
        (FakeResponse(json_error=True), None, ProviderInvalidResponseError),
    ],
)
async def test_post_json_maps_transport_and_response_errors(
    monkeypatch: pytest.MonkeyPatch,
    response: FakeResponse,
    post_error: Exception | None,
    expected_error: type[ProviderExecutionError],
) -> None:
    FakeAsyncClient.response = response
    FakeAsyncClient.post_error = post_error
    monkeypatch.setattr(provider_http.httpx, "AsyncClient", FakeAsyncClient)

    with pytest.raises(expected_error):
        await _post_json("https://provider.invalid", {}, {}, 2.0)


@pytest.mark.parametrize(
    ("provider", "response"),
    [
        (
            OpenAIProvider("openai-key", "openai-model", 12.0),
            {"choices": [{"message": {"content": candidate_json()}}]},
        ),
        (
            AnthropicProvider("anthropic-key", "anthropic-model", 13.0),
            {"content": [{"text": candidate_json()}]},
        ),
        (
            GeminiProvider("gemini-key", "gemini-model", 14.0),
            {"candidates": [{"content": {"parts": [{"text": candidate_json()}]}}]},
        ),
    ],
)
async def test_http_provider_sends_pdf_text_layer_not_raw_bytes(
    monkeypatch: pytest.MonkeyPatch,
    provider: OpenAIProvider | AnthropicProvider | GeminiProvider,
    response: dict[str, Any],
) -> None:
    # Arrange
    post_json = AsyncMock(return_value=response)
    monkeypatch.setattr(provider_http, "_post_json", post_json)
    pdf = build_pdf("FATTURA NUMERO 12345")

    # Act
    await provider.extract_document(pdf, "invoice.pdf", "application/pdf")

    # Assert
    _, payload, _, _ = post_json.await_args.args
    sent = json.dumps(payload)
    assert "FATTURA NUMERO 12345" in sent
    assert "%PDF-" not in sent


async def test_http_provider_rejects_scanned_pdf_without_calling_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange — a PDF with no text layer must not cost a paid provider call
    post_json = AsyncMock()
    monkeypatch.setattr(provider_http, "_post_json", post_json)
    provider = OpenAIProvider("openai-key", "openai-model", 12.0)

    # Act / Assert
    with pytest.raises(DocumentTextExtractionError):
        await provider.extract_document(build_pdf(""), "scan.pdf", "application/pdf")
    post_json.assert_not_awaited()
