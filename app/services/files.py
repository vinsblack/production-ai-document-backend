from fastapi import UploadFile

from app.core.exceptions import FileTooLargeError, UnsupportedFileTypeError

ALLOWED_CONTENT_TYPES = {"application/pdf", "text/plain"}


async def read_and_validate_upload(upload: UploadFile, max_bytes: int) -> bytes:
    content = await upload.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise FileTooLargeError(max_bytes)
    if not content:
        raise UnsupportedFileTypeError()
    if upload.content_type not in ALLOWED_CONTENT_TYPES:
        raise UnsupportedFileTypeError()
    if upload.content_type == "application/pdf":
        if not content.startswith(b"%PDF-"):
            raise UnsupportedFileTypeError()
    elif b"\x00" in content:
        raise UnsupportedFileTypeError()
    return content

