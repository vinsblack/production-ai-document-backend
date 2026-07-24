from io import BytesIO

import pytest
from fastapi import UploadFile

from app.core.exceptions import UnsupportedFileTypeError
from app.services.files import read_and_validate_upload


async def test_valid_pdf_signature() -> None:
    upload = UploadFile(
        filename="invoice.pdf",
        file=BytesIO(b"%PDF-1.7 synthetic"),
        headers={"content-type": "application/pdf"},
    )
    assert await read_and_validate_upload(upload, 100) == b"%PDF-1.7 synthetic"


async def test_binary_plain_text_is_rejected() -> None:
    upload = UploadFile(
        filename="invoice.txt",
        file=BytesIO(b"bad\x00data"),
        headers={"content-type": "text/plain"},
    )
    with pytest.raises(UnsupportedFileTypeError):
        await read_and_validate_upload(upload, 100)

