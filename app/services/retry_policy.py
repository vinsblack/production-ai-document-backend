import asyncio

from sqlalchemy.exc import OperationalError

from app.core.exceptions import RetryableProviderError


def retry_delay(base_seconds: float, attempt: int) -> float:
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    return base_seconds * (2 ** (attempt - 1))


def is_retryable_exception(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            RetryableProviderError,
            TimeoutError,
            asyncio.TimeoutError,
            OperationalError,
        ),
    )


def public_error(exc: Exception) -> tuple[str, str]:
    code = getattr(exc, "code", "PROCESSING_ERROR")
    message = getattr(exc, "message", "Document processing failed.")
    return str(code), str(message)

