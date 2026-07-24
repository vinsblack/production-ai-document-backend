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


@pytest.mark.parametrize(
    "environment",
    ["development", "test", "staging"],
)
def test_health_timeouts_are_configurable_in_every_nonproduction_environment(
    environment: str,
) -> None:
    configured = Settings(
        _env_file=None,
        environment=environment,
        health_postgres_timeout_seconds=1.25,
        health_redis_timeout_seconds=2.5,
    )
    assert configured.health_postgres_timeout_seconds == 1.25
    assert configured.health_redis_timeout_seconds == 2.5


@pytest.mark.parametrize(
    "overrides",
    [
        {"health_postgres_timeout_seconds": 0},
        {"health_redis_timeout_seconds": 0},
        {"health_postgres_timeout_seconds": 31},
        {"health_redis_timeout_seconds": 31},
    ],
)
def test_health_timeouts_are_bounded(overrides) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)


def test_redis_url_is_validated() -> None:
    with pytest.raises(ValidationError):
        Settings(redis_url="http://localhost:6379")
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql://localhost/documents")
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql+asyncpg://localhost")
    with pytest.raises(ValidationError):
        Settings(database_url="not a database url")


def test_stale_threshold_must_exceed_job_timeout() -> None:
    with pytest.raises(ValidationError):
        Settings(job_timeout_seconds=10, job_stale_after_seconds=10)


def test_queued_stale_threshold_is_positive() -> None:
    with pytest.raises(ValidationError):
        Settings(job_queued_stale_after_seconds=0)


def production_settings(**overrides):
    values = {
        "environment": "production",
        "database_url": "postgresql+asyncpg://user:password@db/documents",
        "jwt_secret": "production-jwt-secret-with-at-least-32-characters",
        "api_key_pepper": "production-api-pepper-with-at-least-32-characters",
        "ai_provider": "openai",
        "openai_api_key": "synthetic-production-provider-key",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_valid_production_configuration() -> None:
    configured = production_settings(
        otel_tracing_enabled=True,
        otel_exporter_otlp_endpoint="http://collector:4318/v1/traces",
        health_postgres_timeout_seconds=1.5,
        health_redis_timeout_seconds=2.5,
    )
    assert configured.environment == "production"
    assert configured.otel_tracing_enabled is True
    assert configured.health_postgres_timeout_seconds == 1.5
    assert configured.health_redis_timeout_seconds == 2.5


@pytest.mark.parametrize(
    "overrides",
    [
        {"debug": True},
        {"database_url": "sqlite+aiosqlite:///./production.db"},
        {"jwt_secret": "short"},
        {"api_key_pepper": "short"},
        {"ai_provider": "mock"},
        {"openai_api_key": ""},
        {"access_token_expire_minutes": 60, "refresh_token_expire_days": 0},
        {"rate_limit_window_seconds": 0},
        {"otel_exporter_otlp_endpoint": "collector:4318"},
    ],
)
def test_insecure_or_invalid_production_configuration_is_rejected(overrides) -> None:
    with pytest.raises(ValidationError):
        production_settings(**overrides)
