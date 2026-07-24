import json
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.context import get_correlation_id
from app.core.exceptions import (
    ProviderAuthError,
    ProviderExecutionError,
    ProviderInvalidResponseError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.schemas.extraction import ExtractionCandidate

SYSTEM_PROMPT = (
    "Extract this synthetic or user-provided invoice as JSON matching these fields: "
    "document_type, invoice_number, invoice_date, supplier, customer, currency, subtotal, "
    "tax, total, line_items (description, quantity, unit_price, total), confidence. "
    "Return JSON only."
)


def _text_content(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")[:100_000]


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        self.api_key, self.model = api_key, model
        self.timeout_seconds = timeout_seconds

    async def extract_document(
        self, content: bytes, filename: str, content_type: str
    ) -> ExtractionCandidate:
        del filename, content_type
        payload = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _text_content(content)},
            ],
        }
        data = await _post_json(
            "https://api.openai.com/v1/chat/completions",
            payload,
            {"Authorization": f"Bearer {self.api_key}"},
            self.timeout_seconds,
        )
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderInvalidResponseError() from exc
        return _parse_candidate(content)


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        self.api_key, self.model = api_key, model
        self.timeout_seconds = timeout_seconds

    async def extract_document(
        self, content: bytes, filename: str, content_type: str
    ) -> ExtractionCandidate:
        del filename, content_type
        payload = {
            "model": self.model,
            "max_tokens": 2048,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": _text_content(content)}],
        }
        data = await _post_json(
            "https://api.anthropic.com/v1/messages",
            payload,
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            self.timeout_seconds,
        )
        try:
            content = data["content"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderInvalidResponseError() from exc
        return _parse_candidate(content)


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        self.api_key, self.model = api_key, model
        self.timeout_seconds = timeout_seconds

    async def extract_document(
        self, content: bytes, filename: str, content_type: str
    ) -> ExtractionCandidate:
        del filename, content_type
        payload = {
            "contents": [
                {"parts": [{"text": f"{SYSTEM_PROMPT}\n\n{_text_content(content)}"}]}
            ],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}"
            ":generateContent"
        )
        data = await _post_json(
            url,
            payload,
            {"x-goog-api-key": self.api_key},
            self.timeout_seconds,
        )
        try:
            content = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderInvalidResponseError() from exc
        return _parse_candidate(content)


def _parse_candidate(content: str | bytes | bytearray) -> ExtractionCandidate:
    try:
        return ExtractionCandidate.model_validate_json(content)
    except (ValidationError, ValueError, TypeError) as exc:
        raise ProviderInvalidResponseError() from exc


async def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
) -> dict[str, Any]:
    try:
        request_headers = dict(headers)
        correlation_id = get_correlation_id()
        if correlation_id is not None:
            request_headers.setdefault("X-Correlation-ID", correlation_id)
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(url, json=payload, headers=request_headers)
            response.raise_for_status()
            result: dict[str, Any] = response.json()
            return result
    except httpx.TimeoutException as exc:
        raise ProviderTimeoutError() from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        if status_code == 429:
            raise ProviderRateLimitedError() from exc
        if status_code in {500, 502, 503, 504}:
            raise ProviderUnavailableError() from exc
        if status_code in {401, 403}:
            raise ProviderAuthError() from exc
        raise ProviderExecutionError() from exc
    except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError, ValueError) as exc:
        raise ProviderInvalidResponseError() from exc
