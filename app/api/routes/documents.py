import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile, status

from app.api.dependencies import (
    MetricsDep,
    OperatorPrincipalDep,
    PrincipalDep,
    QueueDep,
    SessionDep,
    SettingsDep,
)
from app.core.exceptions import DocumentNotFoundError
from app.repositories.documents import DocumentRepository
from app.schemas.document import DocumentList, DocumentRead
from app.schemas.job import SubmissionResponse
from app.services.audit import AuditRecord, AuditService
from app.services.files import read_and_validate_upload
from app.services.submission import DocumentSubmissionService

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post(
    "", response_model=SubmissionResponse, status_code=status.HTTP_202_ACCEPTED
)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File(description="PDF or UTF-8/plain text document")],
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
    metrics: MetricsDep,
    principal: PrincipalDep,
    webhook_url: Annotated[str | None, Form()] = None,
) -> SubmissionResponse:
    content = await read_and_validate_upload(file, settings.max_upload_size_bytes)
    result = await DocumentSubmissionService(session, queue, settings, metrics).submit(
        content,
        file.filename or "document",
        file.content_type or "application/octet-stream",
        webhook_url,
        request.state.correlation_id,
    )
    request.state.document_id = str(result.document.id)
    request.state.provider = result.document.provider
    request.state.job_id = str(result.job.id) if result.job else None
    request.state.cache_hit = result.cached
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type=principal.actor_type,
            actor_id=principal.actor_id,
            authentication_method=principal.authentication_method,
            action="document.submit",
            result="success",
            target_type="document",
            target_id=str(result.document.id),
            correlation_id=request.state.correlation_id,
            source_ip=request.client.host if request.client else None,
            metadata={"cached": result.cached},
        )
    )
    return SubmissionResponse(
        document_id=result.document.id,
        job_id=result.job.id if result.job else None,
        status=(
            result.job.status.value
            if result.job is not None
            else result.document.status.value
        ),
        cached=result.cached,
    )


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: uuid.UUID, session: SessionDep, _principal: PrincipalDep
) -> DocumentRead:
    document = await DocumentRepository(session).get(document_id)
    if document is None:
        raise DocumentNotFoundError()
    return DocumentRead.model_validate(document)


@router.post(
    "/{document_id}/retry",
    response_model=SubmissionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_document(
    document_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
    metrics: MetricsDep,
    principal: OperatorPrincipalDep,
) -> SubmissionResponse:
    result = await DocumentSubmissionService(session, queue, settings, metrics).retry(
        document_id,
        request.state.correlation_id,
    )
    await AuditService(session, metrics).record(
        AuditRecord(
            actor_type=principal.actor_type,
            actor_id=principal.actor_id,
            authentication_method=principal.authentication_method,
            action="document.retry",
            result="success",
            target_type="document",
            target_id=str(result.document.id),
            correlation_id=request.state.correlation_id,
            source_ip=request.client.host if request.client else None,
            metadata={"job_id": str(result.job.id) if result.job else None},
        )
    )
    return SubmissionResponse(
        document_id=result.document.id,
        job_id=result.job.id if result.job else None,
        status=result.job.status.value if result.job else result.document.status.value,
        cached=False,
    )


@router.get("", response_model=DocumentList)
async def list_documents(
    session: SessionDep,
    _principal: PrincipalDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentList:
    items, total = await DocumentRepository(session).list(offset, limit)
    return DocumentList(
        items=[DocumentRead.model_validate(item) for item in items],
        total=total,
    )

