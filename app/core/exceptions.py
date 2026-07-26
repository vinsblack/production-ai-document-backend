from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class DomainError(Exception):
    code: str
    message: str
    status_code: int
    details: dict[str, Any] | None = None
    headers: dict[str, str] | None = None


class UnsupportedFileTypeError(DomainError):
    def __init__(self) -> None:
        super().__init__("UNSUPPORTED_FILE_TYPE", "The uploaded file type is not supported.", 415)


class FileTooLargeError(DomainError):
    def __init__(self, max_bytes: int) -> None:
        super().__init__(
            "FILE_TOO_LARGE",
            f"The uploaded file exceeds the maximum size of {max_bytes} bytes.",
            413,
        )


class DocumentTextExtractionError(DomainError):
    def __init__(
        self,
        message: str = (
            "No machine-readable text could be extracted from the document. "
            "Scanned documents are not supported."
        ),
    ) -> None:
        super().__init__("TEXT_EXTRACTION_FAILED", message, 422)


class DocumentNotFoundError(DomainError):
    def __init__(self) -> None:
        super().__init__("DOCUMENT_NOT_FOUND", "The requested document was not found.", 404)


class ProviderExecutionError(DomainError):
    def __init__(self, message: str = "The AI provider could not process the document.") -> None:
        super().__init__("PROVIDER_ERROR", message, 502)


class RetryableProviderError(ProviderExecutionError):
    pass


class ProviderTimeoutError(RetryableProviderError):
    def __init__(self) -> None:
        DomainError.__init__(self, "PROVIDER_TIMEOUT", "The AI provider timed out.", 504)


class ProviderRateLimitedError(RetryableProviderError):
    def __init__(self) -> None:
        DomainError.__init__(
            self, "PROVIDER_RATE_LIMITED", "The AI provider rate limit was reached.", 503
        )


class ProviderUnavailableError(RetryableProviderError):
    def __init__(self) -> None:
        DomainError.__init__(
            self, "PROVIDER_UNAVAILABLE", "The AI provider is temporarily unavailable.", 503
        )


class ProviderAuthError(ProviderExecutionError):
    def __init__(self) -> None:
        DomainError.__init__(
            self, "PROVIDER_AUTH_ERROR", "The AI provider rejected its credentials.", 503
        )


class ProviderInvalidResponseError(ProviderExecutionError):
    def __init__(self) -> None:
        DomainError.__init__(
            self, "PROVIDER_INVALID_RESPONSE", "The AI provider returned an invalid response.", 502
        )


class ProviderConfigurationError(DomainError):
    def __init__(self, provider: str) -> None:
        super().__init__(
            "PROVIDER_NOT_CONFIGURED",
            f"The {provider} provider is not configured.",
            503,
        )


class QueueUnavailableError(DomainError):
    def __init__(self) -> None:
        super().__init__("QUEUE_UNAVAILABLE", "The processing queue is unavailable.", 503)


class JobNotFoundError(DomainError):
    def __init__(self) -> None:
        super().__init__("JOB_NOT_FOUND", "The requested processing job was not found.", 404)


class RetryNotAllowedError(DomainError):
    def __init__(
        self,
        message: str = "The document cannot be retried in its current state.",
    ) -> None:
        super().__init__("RETRY_NOT_ALLOWED", message, 409)


class DependencyUnavailableError(DomainError):
    def __init__(self) -> None:
        super().__init__(
            "DEPENDENCY_UNAVAILABLE",
            "One or more required dependencies are unavailable.",
            503,
        )


class InvalidWebhookUrlError(DomainError):
    def __init__(self) -> None:
        super().__init__("INVALID_WEBHOOK_URL", "The webhook URL is invalid.", 422)


class AuthenticationRequiredError(DomainError):
    def __init__(self, message: str = "Valid authentication credentials are required.") -> None:
        super().__init__(
            "AUTHENTICATION_REQUIRED",
            message,
            401,
            headers={"WWW-Authenticate": "Bearer"},
        )


class AuthorizationDeniedError(DomainError):
    def __init__(self) -> None:
        super().__init__(
            "AUTHORIZATION_DENIED",
            "The authenticated identity is not allowed to perform this action.",
            403,
        )


class ApiKeyNotFoundDomainError(DomainError):
    def __init__(self) -> None:
        super().__init__("API_KEY_NOT_FOUND", "The requested API key was not found.", 404)


class RateLimitExceededError(DomainError):
    def __init__(self, retry_after: int) -> None:
        super().__init__(
            "RATE_LIMIT_EXCEEDED",
            "Too many requests. Retry after the indicated interval.",
            429,
            details={"retry_after": retry_after},
            headers={"Retry-After": str(retry_after)},
        )
