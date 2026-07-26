"""Turn uploaded document bytes into the text handed to an AI provider.

`app/services/files.py` already accepts `application/pdf` uploads and checks the
`%PDF-` magic bytes, so a PDF reaching a provider must be parsed rather than
decoded as UTF-8 — decoding it yields replacement characters, and the provider
would extract fields from noise.

Detection is by magic bytes rather than the request content type: the content
type is client-supplied, the magic bytes are not.
"""

import io

from pypdf import PdfReader

from app.core.exceptions import DocumentTextExtractionError

PDF_MAGIC = b"%PDF-"
MAX_TEXT_CHARS = 100_000


def document_text(content: bytes, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Return the text of `content`, truncated to `max_chars`."""
    if content.startswith(PDF_MAGIC):
        return _pdf_text(content)[:max_chars]
    return content.decode("utf-8", errors="replace")[:max_chars]


def _pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        # ponytail: reads the whole document up front; per-page streaming only
        # matters if PDFs large enough to hurt memory show up in practice.
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # pypdf raises a wide range of parse errors
        raise DocumentTextExtractionError("The document could not be parsed as a PDF.") from exc

    text = "\n".join(pages)
    if not text.strip():
        # A valid PDF with no text layer is a scan. Terminal, not retryable:
        # another attempt cannot conjure a text layer.
        raise DocumentTextExtractionError()
    return text
