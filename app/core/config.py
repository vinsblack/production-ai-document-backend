from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    app_name: str = "Production AI Document Backend"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_prefix: str = "/api/v1"
    database_url: str = "sqlite+aiosqlite:///./documents.db"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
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

    @model_validator(mode="after")
    def validate_job_timeouts(self) -> "Settings":
        if self.job_stale_after_seconds <= self.job_timeout_seconds:
            raise ValueError("JOB_STALE_AFTER_SECONDS must exceed JOB_TIMEOUT_SECONDS")
        return self

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
