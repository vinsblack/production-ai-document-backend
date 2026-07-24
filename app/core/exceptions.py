from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class DomainError(Exception):
    code: str
    message: str
    status_code: int
    details: dict[str, Any] | None = None


class UnsupportedFileTypeError(DomainError):
    def __init__(self) -> None:
        super().__init__(
            "UNSUPPORTED_FILE_TYPE", "The uploaded file type is not supported.", 415
        )


class FileTooLargeError(DomainError):
    def __init__(self, max_bytes: int) -> None:
        super().__init__(
            "FILE_TOO_LARGE",
            f"The uploaded file exceeds the maximum size of {max_bytes} bytes.",
            413,
        )


class DocumentNotFoundError(DomainError):
    def __init__(self) -> None:
        super().__init__("DOCUMENT_NOT_FOUND", "The requested document was not found.", 404)


class ProviderExecutionError(DomainError):
    def __init__(self, message: str = "The AI provider could not process the document.") -> None:
        super().__init__("PROVIDER_ERROR", message, 502)


class ProviderConfigurationError(DomainError):
    def __init__(self, provider: str) -> None:
        super().__init__(
            "PROVIDER_NOT_CONFIGURED",
            f"The {provider} provider is not configured.",
            503,
        )

