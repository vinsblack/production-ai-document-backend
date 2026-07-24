from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.core.exceptions import ProviderExecutionError
from app.models.document import Document, DocumentStatus
from app.schemas.extraction import ExtractionCandidate, LineItem
from app.services.pipeline import DocumentPipeline, _safe_error_message


def extraction_candidate(total: str = "122.00") -> ExtractionCandidate:
    return ExtractionCandidate(
        document_type="invoice",
        invoice_number="INV-SYNTH-PIPELINE",
        invoice_date=date(2026, 2, 1),
        supplier="Synthetic Supplier",
        customer="Synthetic Customer",
        currency="EUR",
        subtotal=Decimal("100.00"),
        tax=Decimal("22.00"),
        total=Decimal(total),
        line_items=[
            LineItem(
                description="Synthetic service",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                total=Decimal("100.00"),
            )
        ],
        confidence=Decimal("0.95"),
    )


def pipeline_with(
    provider_result: ExtractionCandidate | Exception,
    cached: Document | None = None,
) -> tuple[DocumentPipeline, AsyncMock, AsyncMock]:
    repository = AsyncMock()
    repository.get_by_sha256.return_value = cached
    provider = AsyncMock()
    provider.name = "stub"
    if isinstance(provider_result, Exception):
        provider.extract_document.side_effect = provider_result
    else:
        provider.extract_document.return_value = provider_result
    pipeline = DocumentPipeline(repository, provider, Settings(environment="test"))
    return pipeline, repository, provider


@pytest.mark.parametrize(
    ("total", "expected_status", "expected_valid"),
    [
        ("122.00", DocumentStatus.COMPLETED, True),
        ("125.00", DocumentStatus.NEEDS_REVIEW, False),
    ],
)
async def test_pipeline_persists_validation_outcome(
    total: str,
    expected_status: DocumentStatus,
    expected_valid: bool,
) -> None:
    pipeline, repository, provider = pipeline_with(extraction_candidate(total))

    document, cached = await pipeline.process(b"synthetic", "invoice.txt", "text/plain")

    assert cached is False
    assert document.status is expected_status
    assert document.extraction_result is not None
    assert document.validation_result is not None
    assert document.validation_result["is_valid"] is expected_valid
    repository.add.assert_awaited_once_with(document)
    repository.commit.assert_awaited_once()
    provider.extract_document.assert_awaited_once()


async def test_pipeline_returns_cached_document_without_processing() -> None:
    existing = Document(
        filename="cached.txt",
        content_type="text/plain",
        size_bytes=9,
        sha256="0" * 64,
        status=DocumentStatus.COMPLETED,
        provider="mock",
    )
    pipeline, repository, provider = pipeline_with(extraction_candidate(), cached=existing)

    document, cached = await pipeline.process(b"same", "renamed.txt", "text/plain")

    assert document is existing
    assert cached is True
    provider.extract_document.assert_not_awaited()
    repository.add.assert_not_awaited()
    repository.commit.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "expected_message"),
    [
        (ProviderExecutionError("Sanitized provider failure."), "Sanitized provider failure."),
        (ValueError("sensitive parser detail"), "Document extraction or schema validation failed."),
    ],
)
async def test_pipeline_marks_extraction_errors_as_failed(
    error: Exception, expected_message: str
) -> None:
    pipeline, repository, _ = pipeline_with(error)

    document, cached = await pipeline.process(b"synthetic", "invoice.txt", "text/plain")

    assert cached is False
    assert document.status is DocumentStatus.FAILED
    assert document.error_message == expected_message
    assert "sensitive parser detail" not in document.error_message
    repository.commit.assert_awaited_once()


def test_safe_error_message_sanitizes_unknown_exceptions() -> None:
    domain_error = ProviderExecutionError("Public domain message.")
    assert _safe_error_message(domain_error) == "Public domain message."
    assert (
        _safe_error_message(RuntimeError("private implementation detail"))
        == "Document extraction or schema validation failed."
    )

