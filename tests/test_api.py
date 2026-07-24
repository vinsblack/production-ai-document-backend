import uuid

from httpx import AsyncClient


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
    assert response.json() == {"status": "ready"}


async def test_valid_upload_is_completed(client: AsyncClient) -> None:
    response = await upload(client, b"VALID_INVOICE")
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["validation_result"]["is_valid"] is True
    assert body["provider"] == "mock"


async def test_invalid_total_needs_review(client: AsyncClient) -> None:
    response = await upload(client, b"INVALID_TOTAL")
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "NEEDS_REVIEW"
    failed_codes = [
        check["code"] for check in body["validation_result"]["checks"] if not check["passed"]
    ]
    assert "TOTAL_MISMATCH" in failed_codes


async def test_provider_error_is_persisted_as_failed(client: AsyncClient) -> None:
    response = await upload(client, b"PROVIDER_ERROR")
    assert response.status_code == 201
    assert response.json()["status"] == "FAILED"
    assert response.json()["error_message"] == "Synthetic provider failure."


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
    assert first.json()["id"] == second.json()["id"]
    listing = await client.get("/api/v1/documents")
    assert listing.json()["total"] == 1


async def test_get_and_list_documents(client: AsyncClient) -> None:
    created = (await upload(client, b"VALID_INVOICE")).json()
    response = await client.get(f"/api/v1/documents/{created['id']}")
    assert response.status_code == 200
    assert response.json()["id"] == created["id"]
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

