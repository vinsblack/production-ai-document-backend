import pytest

from app.core.exceptions import ProviderTimeoutError, ProviderUnavailableError
from app.services.retry_policy import (
    is_retryable_exception,
    public_error,
    retry_delay,
)


def test_exponential_backoff() -> None:
    assert [retry_delay(5, attempt) for attempt in (1, 2, 3)] == [5, 10, 20]
    with pytest.raises(ValueError):
        retry_delay(5, 0)


def test_retryable_exception_classification() -> None:
    assert is_retryable_exception(ProviderTimeoutError())
    assert is_retryable_exception(ProviderUnavailableError())
    assert is_retryable_exception(TimeoutError())
    assert not is_retryable_exception(ValueError())


def test_public_error_is_sanitized() -> None:
    assert public_error(ProviderTimeoutError()) == (
        "PROVIDER_TIMEOUT",
        "The AI provider timed out.",
    )
    assert public_error(RuntimeError("secret detail")) == (
        "PROCESSING_ERROR",
        "Document processing failed.",
    )

