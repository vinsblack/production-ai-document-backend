import hashlib

from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.models.document import Document, DocumentStatus
from app.providers.base import DocumentAIProvider
from app.repositories.documents import DocumentRepository
from app.services.validation import validate_extraction


class DocumentPipeline:
    def __init__(
        self,
        repository: DocumentRepository,
        provider: DocumentAIProvider,
        settings: Settings,
    ) -> None:
        self.repository = repository
        self.provider = provider
        self.settings = settings

    async def process(
        self, content: bytes, filename: str, content_type: str
    ) -> tuple[Document, bool]:
        digest = hashlib.sha256(content).hexdigest()
        cached = await self.repository.get_by_sha256(digest)
        if cached is not None:
            return cached, True

        document = Document(
            filename=filename,
            content_type=content_type,
            size_bytes=len(content),
            sha256=digest,
            status=DocumentStatus.PROCESSING,
            provider=self.provider.name,
        )
        await self.repository.add(document)
        try:
            candidate = await self.provider.extract_document(content, filename, content_type)
            result = validate_extraction(candidate, self.settings.validation_tolerance)
            document.extraction_result = candidate.model_dump(mode="json")
            document.validation_result = result.model_dump(mode="json")
            document.status = (
                DocumentStatus.COMPLETED if result.is_valid else DocumentStatus.NEEDS_REVIEW
            )
        except (DomainError, ValidationError, ValueError, KeyError) as exc:
            document.status = DocumentStatus.FAILED
            document.error_message = _safe_error_message(exc)
        await self.repository.commit()
        return document, False


def _safe_error_message(exc: Exception) -> str:
    if isinstance(exc, DomainError):
        return exc.message
    return "Document extraction or schema validation failed."

