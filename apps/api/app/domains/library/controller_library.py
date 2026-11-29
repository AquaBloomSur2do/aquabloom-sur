from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.schemas_library import LibraryFileUploadResponse
from apps.api.app.domains.library.service_library import upload_library_file_service

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


@router.post(
    "/files",
    response_model=LibraryFileUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_library_file(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[dict, Depends(verify_supabase_jwt)],
) -> LibraryFileUploadResponse:
    """Carga un archivo a la biblioteca previa validación de tipo y tamaño."""
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El servicio de almacenamiento no está disponible.",
        )

    raw_sub = current_user.get("sub")
    if not raw_sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de usuario inválido.",
        )

    try:
        actor_id = str(UUID(str(raw_sub)))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identificador de usuario inválido en el token.",
        ) from exc

    content = file.file.read()
    return upload_library_file_service(
        supabase,
        raw_filename=file.filename,
        content_type=file.content_type,
        content=content,
        uploaded_by=actor_id,
    )
