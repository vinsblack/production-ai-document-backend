import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import ProviderConfigurationError
from app.providers.factory import get_provider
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

