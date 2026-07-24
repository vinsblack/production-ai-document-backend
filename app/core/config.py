from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

DEVELOPMENT_JWT_SECRET = "development-only-jwt-secret-change-me-0123456789"
DEVELOPMENT_API_KEY_PEPPER = "development-only-api-key-pepper-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    app_name: str = "Production AI Document Backend"
    app_version: str = "1.0.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_prefix: str = "/api/v1"
    database_url: str = "sqlite+aiosqlite:///./documents.db"
    health_postgres_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    health_redis_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    jwt_secret: SecretStr = SecretStr(DEVELOPMENT_JWT_SECRET)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = "production-ai-document-backend"
    jwt_audience: str = "production-ai-document-api"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    api_key_pepper: SecretStr = SecretStr(DEVELOPMENT_API_KEY_PEPPER)
    rate_limit_anonymous_requests: int = Field(default=10, ge=1, le=10000)
    rate_limit_authenticated_requests: int = Field(default=120, ge=1, le=100000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_fail_open: bool = True
    otel_tracing_enabled: bool = False
    otel_service_name: str = "production-ai-document-backend"
    otel_exporter_otlp_endpoint: str | None = None
    max_upload_size_mb: int = Field(default=10, ge=1, le=100)
    validation_tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)
    provider_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    redis_url: str = "redis://localhost:6379/0"
    job_queue_name: str = "document-processing"
    job_max_attempts: int = Field(default=3, ge=1, le=20)
    job_timeout_seconds: int = Field(default=120, ge=1, le=3600)
    job_retry_base_seconds: float = Field(default=5.0, gt=0, le=3600)
    job_queued_stale_after_seconds: int = Field(default=60, ge=1, le=86400)
    job_stale_after_seconds: int = Field(default=300, ge=1, le=86400)
    worker_health_ttl_seconds: int = Field(default=60, ge=5, le=3600)
    webhooks_enabled: bool = False
    webhook_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    webhook_max_attempts: int = Field(default=3, ge=1, le=10)
    ai_provider: Literal["mock", "anthropic", "openai", "gemini"] = "mock"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-20250514"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    @field_validator("api_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/") or value.endswith("/"):
            raise ValueError("API_PREFIX must start with '/' and must not end with '/'")
        return value

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        if not value.startswith(("redis://", "rediss://")):
            raise ValueError("REDIS_URL must use redis:// or rediss://")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        try:
            url = make_url(value)
        except ArgumentError as exc:
            raise ValueError("DATABASE_URL is not a valid SQLAlchemy URL") from exc
        if url.drivername not in {"sqlite+aiosqlite", "postgresql+asyncpg"}:
            raise ValueError(
                "DATABASE_URL must use sqlite+aiosqlite:// or postgresql+asyncpg://"
            )
        if url.drivername == "postgresql+asyncpg" and not url.database:
            raise ValueError("PostgreSQL DATABASE_URL must name a database")
        return value

    @field_validator("jwt_issuer", "jwt_audience", "otel_service_name")
    @classmethod
    def validate_non_empty_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The configured value must not be empty")
        return value

    @field_validator("otel_exporter_otlp_endpoint")
    @classmethod
    def validate_otel_endpoint(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(("http://", "https://")):
            raise ValueError("OTEL_EXPORTER_OTLP_ENDPOINT must use http:// or https://")
        return value

    @model_validator(mode="after")
    def validate_cross_field_settings(self) -> "Settings":
        if self.job_stale_after_seconds <= self.job_timeout_seconds:
            raise ValueError("JOB_STALE_AFTER_SECONDS must exceed JOB_TIMEOUT_SECONDS")
        if self.refresh_token_expire_days * 24 * 60 <= self.access_token_expire_minutes:
            raise ValueError("Refresh-token lifetime must exceed access-token lifetime")
        if self.environment == "production":
            self._validate_production_settings()
        return self

    def _validate_production_settings(self) -> None:
        jwt_secret = self.jwt_secret.get_secret_value()
        api_key_pepper = self.api_key_pepper.get_secret_value()
        if self.debug:
            raise ValueError("DEBUG must be false in production")
        if self.database_url.startswith("sqlite"):
            raise ValueError("Production DATABASE_URL must not use SQLite")
        if len(jwt_secret) < 32 or jwt_secret == DEVELOPMENT_JWT_SECRET:
            raise ValueError("Production JWT_SECRET must be a unique value of at least 32 chars")
        if len(api_key_pepper) < 32 or api_key_pepper == DEVELOPMENT_API_KEY_PEPPER:
            raise ValueError(
                "Production API_KEY_PEPPER must be a unique value of at least 32 chars"
            )
        if self.ai_provider == "mock":
            raise ValueError("Production AI_PROVIDER must use a configured remote provider")
        provider_key = {
            "anthropic": self.anthropic_api_key,
            "openai": self.openai_api_key,
            "gemini": self.gemini_api_key,
        }.get(self.ai_provider, "")
        if not provider_key.strip():
            raise ValueError("The selected production AI provider requires an API key")

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
