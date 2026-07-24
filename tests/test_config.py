import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import ProviderConfigurationError
from app.providers.factory import get_provider
from app.providers.http import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.providers.mock import MockDocumentAIProvider


def test_mock_provider_requires_no_key() -> None:
    provider = get_provider(Settings(ai_provider="mock"))
    assert isinstance(provider, MockDocumentAIProvider)


@pytest.mark.parametrize("name", ["openai", "anthropic", "gemini"])
def test_remote_provider_requires_api_key(name: str) -> None:
    with pytest.raises(ProviderConfigurationError):
        get_provider(Settings(ai_provider=name))


def test_invalid_provider_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(ai_provider="unknown")


def test_upload_limit_and_prefix_are_validated() -> None:
    assert Settings(max_upload_size_mb=2).max_upload_size_bytes == 2 * 1024 * 1024
    with pytest.raises(ValidationError):
        Settings(api_prefix="api/v1")


@pytest.mark.parametrize(
    ("name", "key_field", "provider_type"),
    [
        ("openai", "openai_api_key", OpenAIProvider),
        ("anthropic", "anthropic_api_key", AnthropicProvider),
        ("gemini", "gemini_api_key", GeminiProvider),
    ],
)
def test_provider_factory_injects_configured_timeout(
    name: str,
    key_field: str,
    provider_type: type[OpenAIProvider | AnthropicProvider | GeminiProvider],
) -> None:
    settings = Settings(
        ai_provider=name,
        provider_timeout_seconds=23.5,
        **{key_field: "synthetic-test-key"},
    )
    provider = get_provider(settings)
    assert isinstance(provider, provider_type)
    assert provider.timeout_seconds == 23.5


def test_provider_timeout_is_validated() -> None:
    with pytest.raises(ValidationError):
        Settings(provider_timeout_seconds=0)


def test_redis_url_is_validated() -> None:
    with pytest.raises(ValidationError):
        Settings(redis_url="http://localhost:6379")


def test_stale_threshold_must_exceed_job_timeout() -> None:
    with pytest.raises(ValidationError):
        Settings(job_timeout_seconds=10, job_stale_after_seconds=10)


def test_queued_stale_threshold_is_positive() -> None:
    with pytest.raises(ValidationError):
        Settings(job_queued_stale_after_seconds=0)
