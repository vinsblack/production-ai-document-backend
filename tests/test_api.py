import uuid
from unittest.mock import Mock

from httpx import AsyncClient

from app.api.dependencies import get_db_session
from app.api.routes import metrics as metrics_route
from app.main import app
from app.models.document import Document, DocumentStatus
from app.models.processing_job import JobStatus, ProcessingJob


async def upload(client: AsyncClient, marker: bytes, filename: str = "invoice.txt"):
    return await client.post(
        "/api/v1/documents",
        files={"file": (filename, marker, "text/plain")},
    )


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


async def test_readiness(client: AsyncClient) -> None:
    response = await client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "ok",
        "redis": "ok",
    }


async def test_readiness_reports_unavailable_redis(
    client: AsyncClient, fake_queue
) -> None:
    fake_queue.available = False
    response = await client.get("/api/v1/readiness")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"


async def test_readiness_reports_unavailable_database(client: AsyncClient) -> None:
    previous_override = app.dependency_overrides[get_db_session]

    class BrokenSession:
        async def execute(self, statement):
            del statement
            raise ConnectionError("database offline")

    async def broken_session_override():
        yield BrokenSession()

    app.dependency_overrides[get_db_session] = broken_session_override
    try:
        response = await client.get("/api/v1/readiness")
    finally:
        app.dependency_overrides[get_db_session] = previous_override
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"


async def test_valid_upload_is_queued(client: AsyncClient) -> None:
    response = await upload(client, b"VALID_INVOICE")
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "QUEUED"
    assert body["cached"] is False
    assert body["document_id"]
    assert body["job_id"]


async def test_invalid_total_is_queued_for_worker(client: AsyncClient) -> None:
    response = await upload(client, b"INVALID_TOTAL")
    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"


async def test_provider_error_marker_is_not_processed_by_api(client: AsyncClient) -> None:
    response = await upload(client, b"PROVIDER_ERROR")
    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"


async def test_invalid_webhook_url(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/documents",
        files={"file": ("invoice.txt", b"VALID_INVOICE", "text/plain")},
        data={"webhook_url": "ftp://callback.invalid/result"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_WEBHOOK_URL"


async def test_unsupported_file_type(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/documents",
        files={"file": ("image.png", b"\x89PNG\r\n", "image/png")},
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


async def test_content_is_checked_not_only_extension(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/documents",
        files={"file": ("fake.pdf", b"not a PDF", "application/pdf")},
    )
    assert response.status_code == 415


async def test_file_too_large(client: AsyncClient) -> None:
    response = await upload(client, b"x" * (1024 * 1024 + 1))
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"


async def test_sha256_deduplication(client: AsyncClient) -> None:
    first = await upload(client, b"VALID_INVOICE")
    second = await upload(client, b"VALID_INVOICE", "renamed.txt")
    assert first.json()["document_id"] == second.json()["document_id"]
    assert first.json()["job_id"] == second.json()["job_id"]
    assert second.json()["cached"] is True
    listing = await client.get("/api/v1/documents")
    assert listing.json()["total"] == 1


async def test_get_and_list_documents(client: AsyncClient) -> None:
    created = (await upload(client, b"VALID_INVOICE")).json()
    response = await client.get(f"/api/v1/documents/{created['document_id']}")
    assert response.status_code == 200
    assert response.json()["id"] == created["document_id"]
    assert response.json()["status"] == "RECEIVED"
    listing = await client.get("/api/v1/documents?offset=0&limit=10")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1


async def test_document_not_found(client: AsyncClient) -> None:
    response = await client.get(f"/api/v1/documents/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


async def test_invalid_document_id_has_uniform_error(client: AsyncClient) -> None:
    response = await client.get("/api/v1/documents/not-a-uuid")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"


async def test_get_processing_job(client: AsyncClient) -> None:
    created = (await upload(client, b"VALID_INVOICE")).json()
    response = await client.get(f"/api/v1/jobs/{created['job_id']}")
    assert response.status_code == 200
    assert response.json()["status"] == "QUEUED"
    assert response.json()["document_id"] == created["document_id"]


async def test_job_not_found(client: AsyncClient) -> None:
    response = await client.get(f"/api/v1/jobs/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "JOB_NOT_FOUND"


async def test_failed_document_can_be_retried(
    client: AsyncClient, session_factory
) -> None:
    created = (await upload(client, b"VALID_INVOICE")).json()
    async with session_factory() as session:
        document = await session.get(Document, uuid.UUID(created["document_id"]))
        job = await session.get(ProcessingJob, uuid.UUID(created["job_id"]))
        assert document and job
        document.status = DocumentStatus.FAILED
        document.error_message = "Synthetic failure."
        job.status = JobStatus.FAILED
        job.active_key = None
        await session.commit()

    response = await client.post(
        f"/api/v1/documents/{created['document_id']}/retry"
    )
    body = response.json()
    assert response.status_code == 202
    assert body["document_id"] == created["document_id"]
    assert body["job_id"] != created["job_id"]
    assert body["status"] == "QUEUED"
    assert body["cached"] is False


async def test_non_failed_document_cannot_be_retried(client: AsyncClient) -> None:
    created = (await upload(client, b"VALID_INVOICE")).json()
    response = await client.post(
        f"/api/v1/documents/{created['document_id']}/retry"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RETRY_NOT_ALLOWED"


async def test_metrics_endpoint(client: AsyncClient) -> None:
    await upload(client, b"VALID_INVOICE")
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "documents_uploaded_total 1.0" in response.text
    assert "document_jobs_queued_total 1.0" in response.text


async def test_metrics_endpoint_uses_multiprocess_collector(
    client: AsyncClient,
    monkeypatch,
    tmp_path,
) -> None:
    collector = Mock()
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    monkeypatch.setattr(
        metrics_route.multiprocess,
        "MultiProcessCollector",
        collector,
    )
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert collector.call_args.kwargs["path"] == str(tmp_path)

