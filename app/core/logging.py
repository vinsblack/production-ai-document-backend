import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

from app.core.context import (
    get_actor_id,
    get_authentication_method,
    get_correlation_id,
)

SENSITIVE_PATTERNS = (
    re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\bpdoc_[0-9a-f]{12}_[A-Za-z0-9_-]+\b"),
    re.compile(
        r'(?i)\b(password|access_token|refresh_token|api_key|jwt_secret)'
        r"""(["']?\s*[:=]\s*["']?)[^\s,"'}]+"""
    ),
)


def redact_sensitive_text(value: str) -> str:
    redacted = SENSITIVE_PATTERNS[0].sub(r"\1 [REDACTED]", value)
    redacted = SENSITIVE_PATTERNS[1].sub("[REDACTED_API_KEY]", redacted)
    return SENSITIVE_PATTERNS[2].sub(r"\1\2[REDACTED]", redacted)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
        }
        for key in (
            "request_id",
            "correlation_id",
            "method",
            "path",
            "status_code",
            "duration_ms",
            "document_id",
            "job_id",
            "attempt",
            "worker_id",
            "provider",
            "event",
            "outcome",
            "retryable",
            "actor_id",
            "authentication_method",
            "error_type",
            "action",
            "identity_type",
            "dependency",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        payload.setdefault("correlation_id", get_correlation_id())
        payload.setdefault("actor_id", get_actor_id())
        payload.setdefault("authentication_method", get_authentication_method())
        payload = {key: value for key, value in payload.items() if value is not None}
        return json.dumps(payload, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

