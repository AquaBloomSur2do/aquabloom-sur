"""Endpoints de importación e ingesta sobre PostgreSQL y el almacenamiento en disco.

- `POST /api/v1/imports` → 201 al crear, 200 al reutilizar (`ImportResponse`).
- `POST /api/v1/ingestion/prepared` → 201 (`PreparedInputResponse`).

Acceso: Bearer con sesión vigente. Contrato: `ENDPOINTS_API.md` (Importación e ingesta).
`GET /api/v1/samples` sigue aquí hasta que lo migre el ticket de muestras.
"""

from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from starlette.concurrency import run_in_threadpool

from apps.api.app.core import file_storage
from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.database import supabase
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.ingestion import service_ingestion
from apps.api.app.domains.ingestion.schemas_ingestion import (
    ImportResponse,
    PreparedInputCreate,
    PreparedInputResponse,
    SampleListResponse,
)
from apps.api.app.domains.ingestion.service_ingestion import list_samples_service

router = APIRouter()

imports_router = APIRouter(prefix="/api/v1/imports", tags=["Imports"])
ingestion_router = APIRouter(prefix="/api/v1/ingestion", tags=["Ingestion"])
samples_router = APIRouter(prefix="/api/v1/samples", tags=["Samples"])

HTTP_413_STATUS = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413)

_IMPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **COMMON_ERRORS,
    200: {
        "model": ImportResponse,
        "description": "Reutiliza la importación existente (mismos bytes).",
    },
    400: {"description": "Archivo vacío."},
    409: {"description": "La clave de idempotencia ya se usó con otro archivo."},
    413: {"description": "El archivo supera 100 MiB."},
}
_PREPARED_RESPONSES: dict[int | str, dict[str, Any]] = {
    **COMMON_ERRORS,
    404: {"description": "No existe la importación del archivo original."},
    409: {"description": "Ya existe un insumo con esa clave de origen."},
}


@imports_router.post(
    "",
    response_model=ImportResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_IMPORT_RESPONSES,
)
async def create_import(
    file: Annotated[UploadFile, File(description="Bytes del archivo (1 B a 100 MiB).")],
    api_response: Response,
    _principal: Annotated[dict, Depends(get_current_principal)],
    idempotency_key: Annotated[
        str | None, Header(alias="X-Idempotency-Key", max_length=255)
    ] = None,
) -> dict[str, Any]:
    # Lectura por bloques: el archivo nunca queda completo en memoria.
    idempotency_key = idempotency_key.strip() if idempotency_key is not None else None
    if idempotency_key == "":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave de idempotencia no puede estar vacía.",
        )

    try:
        async with file_storage.stage_import(file) as staged:
            result = await run_in_threadpool(
                service_ingestion.register_import,
                staged.file,
                checksum=staged.sha256,
                file_size=staged.size,
                raw_filename=file.filename,
                content_type=file.content_type,
                idempotency_key=idempotency_key,
            )
    except file_storage.EmptyUploadError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo de importación está vacío.",
        ) from None
    except file_storage.UploadTooLargeError:
        raise HTTPException(
            status_code=HTTP_413_STATUS,
            detail="El archivo supera el tamaño máximo de 100 MiB.",
        ) from None
    except service_ingestion.IdempotencyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La clave de idempotencia ya fue usada con otro archivo.",
        ) from None

    if not result.created:
        api_response.status_code = status.HTTP_200_OK
    return result.record


@ingestion_router.post(
    "/prepared",
    response_model=PreparedInputResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_PREPARED_RESPONSES,
)
def create_prepared_input(
    prepared_input: PreparedInputCreate,
    _principal: Annotated[dict, Depends(get_current_principal)],
) -> dict[str, Any]:
    try:
        return service_ingestion.register_prepared_input(prepared_input)
    except service_ingestion.ImportNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No existe la importación del archivo original.",
        ) from None
    except service_ingestion.SourceKeyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un insumo registrado para esta clave de origen.",
        ) from None


@samples_router.get("", response_model=SampleListResponse)
async def list_samples(
    quarantine: bool | None = Query(
        None, description="Filtrar por estado de cuarentena (true/false)"
    ),
    page: int = Query(1, ge=1, description="Número de página"),
    page_size: int = Query(20, ge=1, le=100, description="Tamaño de página"),
):
    try:
        return list_samples_service(
            supabase, quarantine=quarantine, page=page, page_size=page_size
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al consultar las muestras: {e!s}",
        ) from e


router.include_router(imports_router)
router.include_router(ingestion_router)
router.include_router(samples_router)
