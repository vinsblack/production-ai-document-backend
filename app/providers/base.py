from typing import Protocol

from app.schemas.extraction import ExtractionCandidate


class DocumentAIProvider(Protocol):
    name: str

    async def extract_document(
        self,
        content: bytes,
        filename: str,
        content_type: str,
    ) -> ExtractionCandidate: ...

