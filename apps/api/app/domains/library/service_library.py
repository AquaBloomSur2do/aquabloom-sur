import hashlib
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, status

from apps.api.app.domains.library import domain_library
from apps.api.app.domains.library.domain_library import (
    LibraryFileValidationError,
    validate_library_upload,
)
from apps.api.app.domains.library.model_library import (
    LIBRARY_STORAGE_BUCKET,
    LibraryStorageError,
    upload_library_file_to_storage,
)
from apps.api.app.domains.library.schemas_library import LibraryFileUploadResponse


def upload_library_file_service(
    client: Any,
    *,
    raw_filename: str | None,
    content_type: str | None,
    content: bytes,
    uploaded_by: str,
    max_bytes: int | None = None,
) -> LibraryFileUploadResponse:
    """Valida el archivo antes de subirlo y coordina el envío a Storage."""
    effective_max_bytes = (
        domain_library.MAX_LIBRARY_FILE_BYTES if max_bytes is None else max_bytes
    )
    try:
        safe_name, extension, resolved_mime = validate_library_upload(
            filename=raw_filename,
            content_type=content_type,
            size_bytes=len(content),
            max_bytes=effective_max_bytes,
        )
    except LibraryFileValidationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
        ) from exc

    digest = hashlib.sha256(content).hexdigest()[:16]
    storage_path = f"{uploaded_by}/{uuid4()}-{digest}{extension}"

    try:
        stored = upload_library_file_to_storage(
            client,
            storage_path=storage_path,
            content=content,
            content_type=resolved_mime,
            bucket=LIBRARY_STORAGE_BUCKET,
        )
    except LibraryStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return LibraryFileUploadResponse(
        filename=safe_name,
        extension=extension,
        content_type=resolved_mime,
        size_bytes=len(content),
        bucket=stored["bucket"],
        storage_path=stored["storage_path"],
        uploaded_by=uploaded_by,
    )
