import pytest

from app.core.exceptions import DocumentTextExtractionError, ProviderTimeoutError
from app.providers.mock import MockDocumentAIProvider
from app.services.retry_policy import is_retryable_exception
from app.services.text_extraction import MAX_TEXT_CHARS, document_text


def build_pdf(text: str) -> bytes:
    """Build a minimal single-page PDF in memory.

    Generated instead of committed so the repository stays free of binary
    fixtures.
    """
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(out)


def test_extracts_text_layer_from_pdf() -> None:
    # Arrange
    content = build_pdf("FATTURA NUMERO 12345")

    # Act
    result = document_text(content)

    # Assert
    assert "FATTURA NUMERO 12345" in result


def test_returns_plain_text_unchanged() -> None:
    # Arrange
    content = b"synthetic invoice"

    # Act
    result = document_text(content)

    # Assert
    assert result == "synthetic invoice"


def test_replaces_undecodable_bytes_in_plain_text() -> None:
    # Arrange
    content = b"caff\xe8"

    # Act
    result = document_text(content)

    # Assert
    assert result == "caff�"


def test_raises_when_pdf_carries_no_text_layer() -> None:
    # Arrange — a page whose content stream draws no glyphs, as a scan would
    content = build_pdf("")

    # Act / Assert
    with pytest.raises(DocumentTextExtractionError) as excinfo:
        document_text(content)
    assert excinfo.value.code == "TEXT_EXTRACTION_FAILED"
    assert excinfo.value.status_code == 422


def test_raises_on_corrupt_pdf_instead_of_returning_replacement_characters() -> None:
    # Arrange — valid magic bytes, unparseable body
    content = b"%PDF-1.4\nthis is not actually a pdf body"

    # Act / Assert
    with pytest.raises(DocumentTextExtractionError):
        document_text(content)


def test_truncates_plain_text_to_max_chars() -> None:
    # Arrange
    content = b"x" * (MAX_TEXT_CHARS + 5_000)

    # Act
    result = document_text(content)

    # Assert
    assert len(result) == MAX_TEXT_CHARS


def test_honours_explicit_max_chars() -> None:
    # Arrange
    content = b"abcdefghij"

    # Act
    result = document_text(content, max_chars=4)

    # Assert
    assert result == "abcd"


async def test_mock_provider_reads_behaviour_markers_from_a_pdf_text_layer() -> None:
    # Arrange — the development provider must see the same text the real ones do,
    # otherwise a PDF behaves differently against mock than against a real provider
    provider = MockDocumentAIProvider()
    pdf = build_pdf("PROVIDER_TIMEOUT")

    # Act / Assert
    with pytest.raises(ProviderTimeoutError):
        await provider.extract_document(pdf, "invoice.pdf", "application/pdf")


async def test_mock_provider_extracts_from_a_pdf_without_markers() -> None:
    # Arrange
    provider = MockDocumentAIProvider()
    pdf = build_pdf("FATTURA NUMERO 12345")

    # Act
    candidate = await provider.extract_document(pdf, "invoice.pdf", "application/pdf")

    # Assert
    assert candidate.invoice_number == "INV-SYNTH-001"


def test_extraction_error_is_not_retryable() -> None:
    # Arrange — retrying a scanned PDF would burn provider calls forever
    error = DocumentTextExtractionError()

    # Act
    retryable = is_retryable_exception(error)

    # Assert
    assert retryable is False
