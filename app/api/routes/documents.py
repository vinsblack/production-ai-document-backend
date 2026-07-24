import uuid
from typing import Annotated

from fastapi import APIRouter, File, Query, Request, UploadFile, status

from app.api.dependencies import ProviderDep, SessionDep, SettingsDep
from app.core.exceptions import DocumentNotFoundError
from app.repositories.documents import DocumentRepository
from app.schemas.document import DocumentList, DocumentRead
from app.services.files import read_and_validate_upload
from app.services.pipeline import DocumentPipeline

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File(description="PDF or UTF-8/plain text document")],
    session: SessionDep,
    settings: SettingsDep,
    provider: ProviderDep,
) -> DocumentRead:
    content = await read_and_validate_upload(file, settings.max_upload_size_bytes)
    repository = DocumentRepository(session)
    document, cached = await DocumentPipeline(repository, provider, settings).process(
        content,
        file.filename or "document",
        file.content_type or "application/octet-stream",
    )
    request.state.document_id = str(document.id)
    request.state.provider = document.provider
    request.state.cache_hit = cached
    return DocumentRead.model_validate(document)


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(document_id: uuid.UUID, session: SessionDep) -> DocumentRead:
    document = await DocumentRepository(session).get(document_id)
    if document is None:
        raise DocumentNotFoundError()
    return DocumentRead.model_validate(document)


@router.get("", response_model=DocumentList)
async def list_documents(
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentList:
    items, total = await DocumentRepository(session).list(offset, limit)
    return DocumentList(
        items=[DocumentRead.model_validate(item) for item in items],
        total=total,
    )

