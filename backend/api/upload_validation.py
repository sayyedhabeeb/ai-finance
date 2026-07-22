from collections.abc import Iterable

from fastapi import HTTPException, UploadFile

# NOTE: text/plain, .doc/.docx, and .rtf were intentionally removed from
# this list. A "financial document upload" endpoint that accepts plain
# text or Word documents will happily accept ANY file whose content-type
# a client claims is text/plain — including something that isn't a bill
# at all. Restricting to actual receipt/bill formats (images + PDF) is
# what stops garbage files from reaching the OCR/parsing pipeline.
ALLOWED_DOCUMENT_CONTENT_TYPES = [
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/heic",
    "image/heif",
]

ALLOWED_SPREADSHEET_CONTENT_TYPES = [
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
]

# 20MB is generous for a phone photo of a single receipt/bill while still
# ruling out someone uploading something absurd. 100MB was far too
# permissive for what this endpoint is actually for.
MAX_UPLOAD_SIZE = 20 * 1024 * 1024  # 20 MB

# Extensions matching each allowed content-type above, used as a second,
# independent check. A client can lie about Content-Type, so checking
# the filename extension too catches more of the "wrong file" cases.
_CONTENT_TYPE_EXTENSIONS = {
    "application/pdf": (".pdf",),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/jpg": (".jpg", ".jpeg"),
    "image/webp": (".webp",),
    "image/heic": (".heic",),
    "image/heif": (".heif",),
    "text/csv": (".csv",),
    "application/csv": (".csv",),
    "application/vnd.ms-excel": (".xls",),
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": (".xlsx",),
}


def validate_upload(file: UploadFile, content: bytes, allowed_types: Iterable[str]) -> None:
    """Validate uploaded file content, size, and extension before processing."""
    if not content:
        raise HTTPException(status_code=400, detail="File is empty")

    if len(content) > MAX_UPLOAD_SIZE:
        max_mb = MAX_UPLOAD_SIZE // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File exceeds {max_mb}MB limit")

    allowed_types = list(allowed_types)

    if file.content_type is None or file.content_type not in allowed_types:
        raise HTTPException(
            status_code=415,
            detail=(
                f"Unsupported file type '{file.content_type}'. "
                f"Allowed types: {', '.join(sorted(allowed_types))}"
            ),
        )

    filename = (file.filename or "").lower()
    if filename:
        allowed_extensions = {
            ext
            for content_type in allowed_types
            for ext in _CONTENT_TYPE_EXTENSIONS.get(content_type, ())
        }
        if allowed_extensions and not any(filename.endswith(ext) for ext in allowed_extensions):
            raise HTTPException(
                status_code=415,
                detail=(
                    f"Unsupported file extension for '{file.filename}'. "
                    f"Allowed extensions: {', '.join(sorted(allowed_extensions))}"
                ),
            )
