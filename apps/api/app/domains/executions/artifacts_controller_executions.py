"""Artefacto del modelo de un trabajo de entrenamiento (Ticket B2, AQU-495).

- `POST /api/v1/executions/{job_id}/artifact` (uso interno, `X-Internal-Token`):
  multipart `file` de 1 B a 100 MiB, leído por bloques con `stage_import`.
  201 al crear, 200 si ya estaba guardado con el mismo checksum.
  400 vacío · 404 trabajo inexistente · 409 trabajo que no es `training` o checksum
  distinto · 413 más de 100 MiB.
- `GET /api/v1/executions/{job_id}/artifact` (Bearer + `X-Organization-ID`):
  metadatos en JSON. 403 sin membresía · 404 trabajo o artefacto inexistente ·
  409 trabajo que no es `training`.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from starlette.concurrency import run_in_threadpool

from apps.api.app.core import file_storage
from apps.api.app.core.auth import get_current_user
from apps.api.app.core.dependencies import require_internal_service
from apps.api.app.domains.executions import artifacts_service_executions as service
from apps.api.app.domains.executions.artifacts_schemas_executions import (
    ModelArtifactResponse,
)

router = APIRouter(prefix="/api/v1/executions", tags=["Executions"])

HTTP_413_STATUS = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413)
NO_STORE = "no-store"

JOB_NOT_FOUND = "No se encontró el trabajo científico."
ARTIFACT_NOT_FOUND = "El trabajo todavía no tiene un artefacto de modelo."
NOT_TRAINING = (
    "Solo los trabajos de entrenamiento (training) tienen artefacto de modelo."
)
CHECKSUM_CONFLICT = (
    "El trabajo ya tiene un artefacto con otro contenido (checksum distinto)."
)

UPLOAD_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "model": ModelArtifactResponse,
        "description": "El artefacto ya estaba guardado con el mismo checksum.",
    },
    400: {"description": "Archivo vacío."},
    401: {"description": "Credencial interna ausente o inválida."},
    404: {"description": "Trabajo científico no encontrado."},
    409: {"description": "El trabajo no es `training` o ya tiene otro artefacto."},
    413: {"description": "El archivo supera 100 MiB."},
    503: {"description": "Base de datos o autenticación interna no disponible."},
}

READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Usuario no autenticado o token inválido."},
    403: {"description": "Sin membresía activa en la organización solicitada."},
    404: {"description": "Trabajo o artefacto no encontrado en la organización."},
    409: {"description": "El trabajo no es de entrenamiento (`training`)."},
    503: {"description": "Servicio de base de datos no disponible."},
}


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, service.ArtifactJobNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, JOB_NOT_FOUND)
    if isinstance(exc, service.ArtifactNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, ARTIFACT_NOT_FOUND)
    if isinstance(exc, service.ArtifactJobTypeError):
        return HTTPException(status.HTTP_409_CONFLICT, NOT_TRAINING)
    if isinstance(exc, service.ArtifactChecksumConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, CHECKSUM_CONFLICT)
    if isinstance(exc, service.ArtifactForbiddenError):
        return HTTPException(
            status.HTTP_403_FORBIDDEN,
            "No tienes una membresía activa en la organización solicitada.",
        )
    raise exc


_DOMAIN_ERRORS = (
    service.ArtifactJobNotFoundError,
    service.ArtifactNotFoundError,
    service.ArtifactJobTypeError,
    service.ArtifactChecksumConflictError,
    service.ArtifactForbiddenError,
)


@router.post(
    "/{job_id}/artifact",
    response_model=ModelArtifactResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Guardar el artefacto del modelo de un trabajo de entrenamiento (uso interno)",
    dependencies=[Depends(require_internal_service)],
    responses=UPLOAD_RESPONSES,
)
async def upload_model_artifact(
    job_id: UUID,
    file: Annotated[
        UploadFile, File(description="Bytes del artefacto (1 B a 100 MiB).")
    ],
    response: Response,
) -> dict[str, Any]:
    response.headers["Cache-Control"] = NO_STORE
    try:
        # Lectura por bloques: el archivo nunca queda completo en memoria.
        async with file_storage.stage_import(file) as staged:
            result = await run_in_threadpool(
                service.register_artifact,
                job_id,
                staged.file,
                checksum=staged.sha256,
                file_size=staged.size,
                raw_filename=file.filename,
                content_type=file.content_type,
            )
    except file_storage.EmptyUploadError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "El archivo del artefacto está vacío."
        ) from None
    except file_storage.UploadTooLargeError:
        raise HTTPException(
            HTTP_413_STATUS, "El archivo supera el tamaño máximo de 100 MiB."
        ) from None
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from None

    if not result.created:
        response.status_code = status.HTTP_200_OK
    return result.record


@router.get(
    "/{job_id}/artifact",
    response_model=ModelArtifactResponse,
    summary="Consultar los metadatos del artefacto de un trabajo de entrenamiento",
    responses=READ_RESPONSES,
)
def get_model_artifact(
    job_id: UUID,
    response: Response,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    current_user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> dict[str, Any]:
    response.headers["Cache-Control"] = NO_STORE
    try:
        return service.get_artifact(
            job_id, user_id=current_user["id"], organization_id=organization_id
        )
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from None
